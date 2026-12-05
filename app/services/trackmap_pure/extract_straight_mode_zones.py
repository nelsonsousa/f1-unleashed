"""Extract straight mode zones."""

from __future__ import annotations

import math
from collections import defaultdict

from app.services.trackmap.centerline_extractor import Point, Triangle
from app.services.trackmap.straight_mode_zone_extractor import (
    RED_ON_CENTERLINE_TOL_PT,
    RailInfo,
    TickInfo,
    _bbox_of_tris,
    _colour_triangle_components,
    _cumulative_arc_lengths,
    _dedup_parents,
    _match_tick_to_rail_end,
    _merge_rail_fragments,
    _project_to_centerline,
    _rail_info,
    _rail_start_anchor,
    _sm_label_char_pool,
    _sweep_unclaimed_digit_labels,
    _tick_info,
    _union_bbox,
    _unwrap_delta,
    _walk_label_chain,
)

BBox = tuple[float, float, float, float]

_EXPECTED_RAIL_COUNT = {"normalGrip": 1, "lowGrip": 2}


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _point_dict(p: Point) -> dict:
    return {"x": p[0], "y": p[1]}


def _centerline_points(centerline: dict) -> list[Point]:
    points = [(p["x"], p["y"]) for p in centerline["points"]]
    if not points:
        raise ValueError("extractStraightModeZones: trackObject.centerline has no points")
    return points


def _total_length(centerline: list[Point], cum: list[float]) -> float:
    return cum[-1] + math.hypot(centerline[-1][0] - centerline[0][0],
                                 centerline[-1][1] - centerline[0][1])


def _tri_to_obj_map(curves: list[dict]) -> dict[Triangle, dict]:
    mapping: dict[Triangle, dict] = {}
    for obj in curves:
        if obj.get("type") == "LTCurve" and len(obj.get("pts", [])) == 3:
            mapping[tuple(tuple(p) for p in obj["pts"])] = obj
    return mapping


class _RailEntry:
    def __init__(self, rail: RailInfo, ticks: list[TickInfo], char_pool: list[dict]):
        self.rail = rail
        which_end, tick, anomaly, tick_notes = _match_tick_to_rail_end(ticks, rail)
        self.matched_tick = tick
        self.tick_anomaly = anomaly
        notes = list(tick_notes)

        if which_end == "end1":
            self.start_point, self.end_point = rail.end1_point, rail.end2_point
        elif which_end == "end2":
            self.start_point, self.end_point = rail.end2_point, rail.end1_point
        else:
            self.start_point, self.end_point = None, None
        self.start_resolved = which_end is not None

        anchor = _rail_start_anchor(rail, ticks)
        digit, claimed = _walk_label_chain(anchor, char_pool)
        self.digit = digit
        self.claimed = claimed
        self.label_distance = (
            math.hypot(anchor[0] - claimed[0]["centroid"][0], anchor[1] - claimed[0]["centroid"][1])
            if digit is not None else None
        )
        if digit is None:
            notes.append("rail-anchored nearest-character walk from this rail's own start "
                          "point found no qualifying SM label")
        self.notes = notes


def _build_rail_entries(components: list[list[Triangle]], centerline: list[Point],
                         cum: list[float], total_length: float, char_pool: list[dict]
                         ) -> tuple[list[_RailEntry], list[TickInfo]]:
    rail_components = [c for c in components if len(c) > 2]
    tick_components = [c for c in components if len(c) == 2]
    ticks = [_tick_info(c, centerline, cum) for c in tick_components]
    rails = [_rail_info(c, centerline, cum, total_length) for c in rail_components]
    entries = [_RailEntry(rail, ticks, char_pool) for rail in rails]
    return entries, ticks


def _raw_candidate(entry: _RailEntry) -> dict:
    return {
        "startPoint": _point_dict(entry.start_point) if entry.start_point else None,
        "endPoint": _point_dict(entry.end_point) if entry.end_point else None,
        "nTriangles": entry.rail.n_triangles,
    }


def _single_rail_zone(number: int, entries: list[_RailEntry]) -> dict:
    entry = entries[0]
    return {
        "number": number,
        "startPoint": _point_dict(entry.start_point) if entry.start_point else None,
        "endPoint": _point_dict(entry.end_point) if entry.end_point else None,
        "resolved": entry.start_resolved,
        "railCount": 1,
        "labelDistancePt": entry.label_distance,
        "notes": list(entry.notes),
    }


def _pair_rail_zone(number: int, entries: list[_RailEntry]) -> dict:
    a, b = entries
    notes = list(a.notes) + list(b.notes)

    if a.start_resolved and b.start_resolved:
        start = ((a.start_point[0] + b.start_point[0]) / 2, (a.start_point[1] + b.start_point[1]) / 2)
        resolved = True
    elif a.start_resolved or b.start_resolved:
        start = a.start_point if a.start_resolved else b.start_point
        resolved = True
        notes.append("only one of this zone's two rails had a matched start-tick -- using "
                      "it alone for the pair's start")
    else:
        start, resolved = None, False

    end_far_apart = None
    if a.end_point is not None and b.end_point is not None:
        end_far_apart = math.hypot(a.end_point[0] - b.end_point[0], a.end_point[1] - b.end_point[1])
        end = ((a.end_point[0] + b.end_point[0]) / 2, (a.end_point[1] + b.end_point[1]) / 2)
    else:
        end = a.end_point or b.end_point

    label_distance = None
    distances = [d for d in (a.label_distance, b.label_distance) if d is not None]
    if distances:
        label_distance = max(distances)

    return {
        "number": number,
        "startPoint": _point_dict(start) if start else None,
        "endPoint": _point_dict(end) if end else None,
        "resolved": resolved,
        "railCount": 2,
        "endFarApartDistancePt": end_far_apart,
        "labelDistancePt": label_distance,
        "notes": notes,
    }


def _anomalous_zone(number: int, entries: list[_RailEntry], expected: int) -> dict:
    return {
        "number": number,
        "startPoint": None,
        "endPoint": None,
        "resolved": False,
        "railCount": len(entries),
        "labelDistancePt": None,
        "notes": [(f"expected {expected} rail(s) resolved to this zone number, found "
                   f"{len(entries)} -- reporting raw candidates rather than guessing which "
                   f"belong together")],
        "rawRailCandidates": [_raw_candidate(e) for e in entries],
    }


def _assemble_zones(grip_key: str, entries: list[_RailEntry]) -> tuple[list[dict], list[dict]]:
    expected = _EXPECTED_RAIL_COUNT[grip_key]
    by_digit: dict[int, list[_RailEntry]] = defaultdict(list)
    unresolved: list[dict] = []

    for entry in entries:
        if entry.digit is None:
            unresolved.append({
                "colour": grip_key,
                "nTriangles": entry.rail.n_triangles,
                "bbox": entry.rail.bbox,
                "startPoint": _point_dict(entry.start_point) if entry.start_point else None,
                "endPoint": _point_dict(entry.end_point) if entry.end_point else None,
                "reason": "no SM label resolved for this rail via its own start-anchored "
                          "character walk",
            })
            continue
        by_digit[int(entry.digit)].append(entry)

    zones = []
    for number in sorted(by_digit):
        group = by_digit[number]
        if len(group) == expected == 1:
            zones.append(_single_rail_zone(number, group))
        elif len(group) == expected == 2:
            zones.append(_pair_rail_zone(number, group))
        else:
            zones.append(_anomalous_zone(number, group, expected))

    return zones, unresolved


_SPLIT_RAIL_START_MATCH_TOL_PT = 0.5
_SPLIT_RAIL_END_DIVERGE_TOL_PT = 0.5

_OTHER_GRIP = {"normalGrip": "lowGrip", "lowGrip": "normalGrip"}


def _point_tuple(d: dict | None) -> Point | None:
    return (d["x"], d["y"]) if d is not None else None


def _points_close(a: Point | None, b: Point | None, tol: float) -> bool:
    if a is None or b is None:
        return False
    return math.hypot(a[0] - b[0], a[1] - b[1]) <= tol


def _entries_by_digit(entries: list[_RailEntry]) -> dict[int, list[_RailEntry]]:
    by_digit: dict[int, list[_RailEntry]] = defaultdict(list)
    for entry in entries:
        if entry.digit is not None:
            by_digit[int(entry.digit)].append(entry)
    return by_digit


def _interrupted_rail_split_candidates(zone: dict, grip_entries_by_digit: dict[int, list[_RailEntry]]
                                        ) -> list[_RailEntry] | None:
    if zone["resolved"] or "rawRailCandidates" not in zone or zone["railCount"] != 2:
        return None
    candidates = grip_entries_by_digit.get(zone["number"])
    if candidates is None or len(candidates) != 2:
        return None
    a, b = candidates
    if not (a.start_resolved and b.start_resolved and a.end_point and b.end_point):
        return None
    if not _points_close(a.start_point, b.start_point, _SPLIT_RAIL_START_MATCH_TOL_PT):
        return None
    if _points_close(a.end_point, b.end_point, _SPLIT_RAIL_END_DIVERGE_TOL_PT):
        return None
    return candidates


def _resolve_interrupted_rail_split(number: int, candidates: list[_RailEntry],
                                     target_end_point: Point) -> dict:
    chosen = min(candidates, key=lambda e: math.hypot(e.end_point[0] - target_end_point[0],
                                                        e.end_point[1] - target_end_point[1]))
    discarded = next(e for e in candidates if e is not chosen)
    zone = _single_rail_zone(number, [chosen])
    zone["notes"] = zone["notes"] + [(
        "resolved from 2 raw candidates sharing the same start point (one physical rail "
        "whose draw was interrupted partway) by matching end point against the "
        f"same-numbered zone on the other grip side; discarded a {discarded.rail.n_triangles}"
        f"-triangle candidate in favour of this {chosen.rail.n_triangles}-triangle one"
    )]
    return zone


_EXTRA_RAIL_END_MATCH_TOL_PT = 1.0
_EXTRA_RAIL_END_DIVERGE_MIN_PT = 5.0


def _extra_rail_candidates(zone: dict, grip: str, grip_entries_by_digit: dict[int, list[_RailEntry]]
                            ) -> list[_RailEntry] | None:
    expected = _EXPECTED_RAIL_COUNT[grip]
    if zone["resolved"] or "rawRailCandidates" not in zone or zone["railCount"] <= expected:
        return None
    candidates = grip_entries_by_digit.get(zone["number"])
    if candidates is None or len(candidates) != zone["railCount"]:
        return None
    return candidates


def _resolve_extra_rail(number: int, candidates: list[_RailEntry], target_end_point: Point,
                         expected: int) -> dict | None:
    keep = [e for e in candidates
            if e.start_resolved and e.end_point is not None
            and _points_close(e.end_point, target_end_point, _EXTRA_RAIL_END_MATCH_TOL_PT)]
    if len(keep) != expected:
        return None
    extra = [e for e in candidates if e not in keep]
    if any(e.end_point is not None and _points_close(e.end_point, target_end_point, _EXTRA_RAIL_END_DIVERGE_MIN_PT)
           for e in extra):
        return None
    zone = _pair_rail_zone(number, keep) if expected == 2 else _single_rail_zone(number, keep)
    zone["notes"] = zone["notes"] + [(
        f"discarded {len(extra)} extra rail candidate(s) "
        f"({', '.join(str(e.rail.n_triangles) + ' triangles' for e in extra)}) that do not start "
        "and end like this zone's rails against the same-numbered zone on the other grip side"
    )]
    return zone


def _resolve_split_rail_ambiguities(zones_by_grip: dict[str, list[dict]],
                                     entries_by_grip: dict[str, list[_RailEntry]]
                                     ) -> dict[str, list[dict]]:
    grip_entries_by_digit = {grip: _entries_by_digit(entries)
                              for grip, entries in entries_by_grip.items()}
    resolved_end_by_number = {
        grip: {z["number"]: _point_tuple(z["endPoint"]) for z in zones
               if z["resolved"] and z.get("endPoint") is not None}
        for grip, zones in zones_by_grip.items()
    }

    fixed: dict[str, list[dict]] = {}
    for grip, zones in zones_by_grip.items():
        new_zones = []
        for zone in zones:
            candidates = _interrupted_rail_split_candidates(zone, grip_entries_by_digit[grip])
            target = (resolved_end_by_number[_OTHER_GRIP[grip]].get(zone["number"])
                      if candidates else None)
            if candidates and target is not None:
                new_zones.append(_resolve_interrupted_rail_split(zone["number"], candidates, target))
                continue
            extra = _extra_rail_candidates(zone, grip, grip_entries_by_digit[grip])
            extra_target = (resolved_end_by_number[_OTHER_GRIP[grip]].get(zone["number"])
                            if extra else None)
            repaired = (_resolve_extra_rail(zone["number"], extra, extra_target, _EXPECTED_RAIL_COUNT[grip])
                        if extra_target is not None else None)
            new_zones.append(repaired if repaired is not None else zone)
        fixed[grip] = new_zones
    return fixed


def _panel_zone_numbers(panel_list: list[dict]) -> set[int]:
    return {i + 1 for i, entry in enumerate(panel_list) if entry}


def _zone_number_set_check(found: set[int], panel: set[int]) -> dict:
    return {
        "foundOnTrack": sorted(found),
        "fromInfoPanel": sorted(panel),
        "missing": sorted(panel - found),
        "extra": sorted(found - panel),
        "matches": found == panel,
    }


def _zone_arc(centerline: list[Point], cum: list[float], point: dict | None) -> float | None:
    if point is None:
        return None
    return _project_to_centerline(centerline, cum, (point["x"], point["y"])).arc_length


def _overlap_entry(number: int, red: dict, blue: dict, centerline: list[Point],
                    cum: list[float], total_length: float, scale: float | None) -> dict:
    red_start = _zone_arc(centerline, cum, red["startPoint"])
    red_end = _zone_arc(centerline, cum, red["endPoint"])
    blue_start_raw = _zone_arc(centerline, cum, blue["startPoint"])
    blue_end_raw = _zone_arc(centerline, cum, blue["endPoint"])

    if None in (red_start, red_end, blue_start_raw, blue_end_raw):
        return {
            "number": number,
            "normalGripStartArcPt": red_start, "normalGripEndArcPt": red_end,
            "lowGripStartArcPt": blue_start_raw, "lowGripEndArcPt": blue_end_raw,
            "note": "one or both zones have an unresolved start/end point -- overlap not computed",
        }

    blue_start = red_start + _unwrap_delta(total_length, blue_start_raw - red_start)
    blue_end = red_start + _unwrap_delta(total_length, blue_end_raw - red_start)
    red_lo, red_hi = sorted((red_start, red_end))
    blue_lo, blue_hi = sorted((blue_start, blue_end))

    overlap = max(0.0, min(red_hi, blue_hi) - max(red_lo, blue_lo))
    start_offset = blue_start - red_start

    entry = {
        "number": number,
        "normalGripStartArcPt": red_start, "normalGripEndArcPt": red_end,
        "lowGripStartArcPt": blue_start_raw, "lowGripEndArcPt": blue_end_raw,
        "overlapArcPt": overlap,
        "startOffsetArcPt": start_offset,
    }
    if scale is not None:
        entry["overlapM"] = overlap * scale
        entry["startOffsetM"] = start_offset * scale
    entry["note"] = (
        f"zones overlap by {overlap:.2f}pt" if overlap > 0
        else f"low-grip zone starts {'after' if start_offset > 0 else 'before'} "
             f"normal-grip zone by {abs(start_offset):.2f}pt (no overlap)"
    )
    return entry


def extract_straight_mode_zones(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    legend = track_object.get("legend")
    if not legend or "straightMode" not in legend:
        raise ValueError(
            "extractStraightModeZones: trackObject.legend.straightMode missing -- "
            "extract_legend must run before extract_straight_mode_zones")
    normal_colour = legend["straightMode"]["normalGrip"]["colour"]
    low_colour = legend["straightMode"]["lowGrip"]["colour"]
    if normal_colour is None or low_colour is None:
        raise ValueError(
            "extractStraightModeZones: legend.straightMode normalGrip/lowGrip colour is missing")

    centerline_dict = track_object.get("centerline")
    if not centerline_dict:
        raise ValueError(
            "extractStraightModeZones: trackObject.centerline missing -- extract_centerline "
            "must run before extract_straight_mode_zones")
    track_data = track_object.get("trackData")
    if not track_data or "straightMode" not in track_data:
        raise ValueError(
            "extractStraightModeZones: trackObject.trackData.straightMode missing -- "
            "extract_info_panel must run before extract_straight_mode_zones")

    centerline = _centerline_points(centerline_dict)
    cum = _cumulative_arc_lengths(centerline)
    total_length = _total_length(centerline, cum)
    scale = track_data["trackLength"] / total_length if total_length > 0 else None

    curves = [obj for obj in elements if not _is_string_object(obj)]
    strings = [obj for obj in elements if _is_string_object(obj)]
    tri_to_obj = _tri_to_obj_map(curves)

    claimed_tris: set[Triangle] = set()
    claimed_label_parents: list[dict] = []
    excluded_rails: list[dict] = []

    grip_colours = {"normalGrip": normal_colour, "lowGrip": low_colour}
    zones_by_grip: dict[str, list[dict]] = {}
    entries_by_grip: dict[str, list[_RailEntry]] = {}
    unresolved_rails: list[dict] = []

    for grip_key, colour in grip_colours.items():
        components = _merge_rail_fragments(
            _colour_triangle_components(curves, colour, None, None),
            centerline, cum, total_length)
        char_pool = _sm_label_char_pool(strings, colour, None, None)
        entries, ticks = _build_rail_entries(components, centerline, cum, total_length, char_pool)

        for c in components:
            claimed_tris.update(tuple(t) for t in c)

        if grip_key == "normalGrip":
            genuine, off_centreline = [], []
            for entry in entries:
                (genuine if entry.rail.max_perp_distance <= RED_ON_CENTERLINE_TOL_PT
                 else off_centreline).append(entry)
            for entry in off_centreline:
                excluded_rails.append({
                    "colour": grip_key,
                    "nTriangles": entry.rail.n_triangles,
                    "bbox": entry.rail.bbox,
                    "maxPerpDistancePt": entry.rail.max_perp_distance,
                    "reason": f"max perpendicular distance to centreline "
                              f"{entry.rail.max_perp_distance:.3f}pt exceeds the on-centreline "
                              f"tolerance ({RED_ON_CENTERLINE_TOL_PT}pt) -- not a genuine "
                              f"straight-mode zone rail (e.g. a pit-lane branch)",
                })
            entries = genuine

        zones, unresolved = _assemble_zones(grip_key, entries)
        zones_by_grip[grip_key] = zones
        entries_by_grip[grip_key] = entries
        unresolved_rails.extend(unresolved)

        successfully_labelled = [e for e in entries if e.digit is not None]
        for e in successfully_labelled:
            claimed_label_parents.extend(_dedup_parents(e.claimed))
        already_claimed_ids = {id(s) for s in claimed_label_parents}
        claimed_label_parents.extend(
            _sweep_unclaimed_digit_labels(char_pool, already_claimed_ids))

    zones_by_grip = _resolve_split_rail_ambiguities(zones_by_grip, entries_by_grip)

    validation_overlap = []
    normal_by_number = {z["number"]: z for z in zones_by_grip["normalGrip"] if z.get("resolved")}
    low_by_number = {z["number"]: z for z in zones_by_grip["lowGrip"] if z.get("resolved")}
    for number in sorted(set(normal_by_number) & set(low_by_number)):
        validation_overlap.append(_overlap_entry(
            number, normal_by_number[number], low_by_number[number], centerline, cum,
            total_length, scale))

    found_normal = {z["number"] for z in zones_by_grip["normalGrip"]}
    found_low = {z["number"] for z in zones_by_grip["lowGrip"]}
    panel_normal = _panel_zone_numbers(track_data["straightMode"]["normalGrip"])
    panel_low = _panel_zone_numbers(track_data["straightMode"]["lowGrip"])

    straight_mode_zones = {
        "normalGrip": zones_by_grip["normalGrip"],
        "lowGrip": zones_by_grip["lowGrip"],
        "excludedRails": excluded_rails,
        "unresolvedRails": unresolved_rails,
        "validation": {
            "zoneOverlap": validation_overlap,
            "zoneNumberSet": {
                "normalGrip": _zone_number_set_check(found_normal, panel_normal),
                "lowGrip": _zone_number_set_check(found_low, panel_low),
            },
        },
    }

    removed_ids = {id(tri_to_obj[t]) for t in claimed_tris if t in tri_to_obj}
    removed_ids |= {id(s) for s in claimed_label_parents}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    new_track_object = {**track_object, "straightModeZones": straight_mode_zones}

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
