"""Extract marshall sectors."""

from __future__ import annotations

import math

from app.services.trackmap.checkered_flag_matcher import _colours_match, COLOUR_MATCH_TOL
from app.services.trackmap.straight_mode_zone_extractor import (
    Point,
    _cumulative_arc_lengths,
    _project_to_centerline,
)

MIN_BOX_DIM_PT = 2.0
LABEL_CONTAINMENT_TOL_PT = 3.0
CHAIN_TOL_PT = 1.5
VALIDATION_MATCH_TOL_PT = 2.0
CHINA_TARGET_PANEL = "20"
DEFAULT_TARGET_PANEL = "1"


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _bbox_dims(bbox: list[float]) -> tuple[float, float]:
    return bbox[2] - bbox[0], bbox[3] - bbox[1]


def _bbox_centroid(bbox: list[float]) -> Point:
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def _bbox_length(bbox: list[float]) -> float:
    x0, y0, x1, y1 = bbox
    return math.hypot(x1 - x0, y1 - y0)


def _bbox_union(bboxes: list[list[float]]) -> list[float]:
    return [
        min(b[0] for b in bboxes),
        min(b[1] for b in bboxes),
        max(b[2] for b in bboxes),
        max(b[3] for b in bboxes),
    ]


def _bbox_within(inner: list[float], outer: list[float], tol: float) -> bool:
    return (
        inner[0] >= outer[0] - tol and inner[2] <= outer[2] + tol
        and inner[1] >= outer[1] - tol and inner[3] <= outer[3] + tol
    )


def _bbox_close(a: list[float], b: list[float], tol: float) -> bool:
    return not (
        a[2] + tol < b[0] or b[2] + tol < a[0]
        or a[3] + tol < b[1] or b[3] + tol < a[1]
    )


def _centerline_points(centerline: dict) -> list[Point]:
    points = [(p["x"], p["y"]) for p in centerline["points"]]
    if not points:
        raise ValueError("extractMarshallSectors: trackObject.centerline has no points")
    return points


def _is_panel_border_candidate(obj: dict, icon_colour: object) -> bool:
    if _is_string_object(obj) or obj.get("fill") or not obj.get("stroke"):
        return False
    if len(obj.get("pts", [])) not in (4, 5):
        return False
    if not _colours_match(obj.get("stroking_color"), icon_colour, COLOUR_MATCH_TOL):
        return False
    width, height = _bbox_dims(obj["bbox"])
    return width >= MIN_BOX_DIM_PT and height >= MIN_BOX_DIM_PT


NEAR_DUPLICATE_BORDER_TOL_PT = 1.0


def _is_near_duplicate_bbox(a: list[float], b: list[float], tol: float) -> bool:
    return all(abs(a[i] - b[i]) <= tol for i in range(4))


def _find_panel_borders(elements: list[dict], icon_colour: object
                         ) -> tuple[list[dict], list[dict]]:
    candidates = [o for o in elements if _is_panel_border_candidate(o, icon_colour)]
    seen_bboxes: set[tuple] = set()
    exact_deduped: list[dict] = []
    for obj in candidates:
        key = tuple(obj["bbox"])
        if key not in seen_bboxes:
            seen_bboxes.add(key)
            exact_deduped.append(obj)

    borders: list[dict] = []
    discarded: list[dict] = []
    for obj in exact_deduped:
        duplicate_of = next(
            (kept for kept in borders
             if _is_near_duplicate_bbox(obj["bbox"], kept["bbox"], NEAR_DUPLICATE_BORDER_TOL_PT)),
            None,
        )
        if duplicate_of is None:
            borders.append(obj)
        else:
            discarded.append(obj)
    return borders, discarded


def _match_label_strings(strings: list[dict], border_bbox: list[float],
                          label_colour: object) -> list[dict]:
    matched = [
        s for s in strings
        if _colours_match(s.get("color"), label_colour, COLOUR_MATCH_TOL)
        and _bbox_within(s["bbox"], border_bbox, LABEL_CONTAINMENT_TOL_PT)
    ]
    return sorted(matched, key=lambda s: s["bbox"][0])


def _find_leader_dot_fragments(border_bbox: list[float], pool: list[dict]) -> list[dict]:
    visited: list[dict] = []
    frontier_bboxes = [border_bbox]
    remaining = list(pool)
    changed = True
    while changed:
        changed = False
        still_remaining = []
        for obj in remaining:
            if any(_bbox_close(obj["bbox"], f, CHAIN_TOL_PT) for f in frontier_bboxes):
                visited.append(obj)
                frontier_bboxes.append(obj["bbox"])
                changed = True
            else:
                still_remaining.append(obj)
        remaining = still_remaining
    return visited


def _farthest_point(points: list[Point], reference: Point) -> Point:
    return max(
        points,
        key=lambda p: math.hypot(p[0] - reference[0], p[1] - reference[1]),
    )


def _leader_vertices(leader: dict) -> list[Point]:
    pts = leader.get("pts")
    if pts:
        return [(p[0], p[1]) for p in pts]
    x0, y0, x1, y1 = leader["bbox"]
    return [(x0, y0), (x1, y1)]


def _resolve_dot_position(border_bbox: list[float], fragments: list[dict],
                           label_bboxes: list[list[float]]) -> Point:
    if not fragments:
        return _bbox_centroid(_bbox_union(label_bboxes))

    leader = max(fragments, key=lambda o: _bbox_length(o["bbox"]))
    rest = [o for o in fragments if o is not leader]

    if rest:
        return _bbox_centroid(_bbox_union([o["bbox"] for o in rest]))

    border_centroid = _bbox_centroid(border_bbox)
    return _farthest_point(_leader_vertices(leader), border_centroid)


def _is_leader_dot_candidate(obj: dict, border_colour: object) -> bool:
    if _is_string_object(obj):
        return False
    if obj.get("fill") and len(obj.get("pts", [])) == 3:
        return False
    return (
        _colours_match(obj.get("stroking_color"), border_colour, COLOUR_MATCH_TOL)
        or _colours_match(obj.get("non_stroking_color"), border_colour, COLOUR_MATCH_TOL)
    )


def _is_contained_in_any_border(bbox: list[float], border_bboxes: list[list[float]],
                                 tol: float = 0.5) -> bool:
    return any(
        bbox[0] >= b[0] - tol and bbox[2] <= b[2] + tol
        and bbox[1] >= b[1] - tol and bbox[3] <= b[3] + tol
        for b in border_bboxes
    )


def _total_arc_length(centerline_points: list[Point], cum: list[float]) -> float:
    first, last = centerline_points[0], centerline_points[-1]
    return cum[-1] + math.hypot(first[0] - last[0], first[1] - last[1])


def _cyclic_forward(total: float, a: float, b: float) -> float:
    return (b - a) % total


def _project_to_centerline_within_arc(centerline: list[Point], cum: list[float],
                                       point: Point, total: float, lo: float, hi: float
                                       ) -> tuple[Point, float, float] | None:
    windows = [(lo, hi)] if lo <= hi else [(lo, total), (0.0, hi)]
    n = len(centerline)
    best: tuple[Point, float, float] | None = None
    for i in range(n):
        a = centerline[i]
        b = centerline[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        seg_len2 = dx * dx + dy * dy
        seg_len = math.sqrt(seg_len2)
        if seg_len <= 1e-9:
            continue
        seg_lo, seg_hi = cum[i], cum[i] + seg_len
        t_free = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / seg_len2
        for window_lo, window_hi in windows:
            overlap_lo, overlap_hi = max(seg_lo, window_lo), min(seg_hi, window_hi)
            if overlap_hi < overlap_lo:
                continue
            t = min(max(t_free, (overlap_lo - seg_lo) / seg_len),
                    (overlap_hi - seg_lo) / seg_len)
            t = max(0.0, min(1.0, t))
            proj = (a[0] + t * dx, a[1] + t * dy)
            distance = math.hypot(point[0] - proj[0], point[1] - proj[1])
            if best is None or distance < best[1]:
                best = (proj, distance, cum[i] + t * seg_len)
    return best


def _panels_in_number_order(panels: list[dict]) -> list[dict]:
    ordered = [(value, p) for p in panels
               if (value := _numeric_value(p["number"])) is not None]
    ordered.sort(key=lambda item: (item[0], item[1]["_arcLength"]))
    return [p for _, p in ordered]


def _arc_direction(ordered: list[dict], total: float) -> int:
    n = len(ordered)
    forward = sum(_cyclic_forward(total, ordered[i]["_arcLength"],
                                  ordered[(i + 1) % n]["_arcLength"]) for i in range(n))
    backward = sum(_cyclic_forward(total, ordered[(i + 1) % n]["_arcLength"],
                                   ordered[i]["_arcLength"]) for i in range(n))
    return 1 if forward <= backward else -1


def _resnap_warning(correction: dict) -> str:
    frm, to = correction["fromPosition"], correction["toPosition"]
    return (
        f"marshal panel {correction['number']}: arc-length position non-monotonic "
        f"relative to neighbouring panels {correction['previousNumber']} and "
        f"{correction['followingNumber']} -- corrected from "
        f"({frm['x']:.2f}, {frm['y']:.2f}) [arc {correction['fromArcLength']:.2f}pt] to "
        f"({to['x']:.2f}, {to['y']:.2f}) [arc {correction['toArcLength']:.2f}pt], "
        f"re-projected onto the centreline between those two panels "
        f"(arc window {correction['arcWindow']['from']:.2f}-"
        f"{correction['arcWindow']['to']:.2f}pt)"
    )


def _resnap_non_monotonic(panels: list[dict], centerline_points: list[Point],
                           cum: list[float], total: float) -> list[dict]:
    ordered = _panels_in_number_order(panels)
    if len(ordered) < 3:
        return []
    seq = ordered if _arc_direction(ordered, total) == 1 else list(reversed(ordered))
    corrections: list[dict] = []
    for i in range(len(seq)):
        previous, current, following = seq[i - 1], seq[i], seq[(i + 1) % len(seq)]
        lo, hi = previous["_arcLength"], following["_arcLength"]
        offset = _cyclic_forward(total, lo, current["_arcLength"])
        if 0.0 < offset <= _cyclic_forward(total, lo, hi):
            continue
        raw = (current["rawPosition"]["x"], current["rawPosition"]["y"])
        snapped = _project_to_centerline_within_arc(centerline_points, cum, raw, total, lo, hi)
        if snapped is None:
            continue
        point, distance, arc = snapped
        corrections.append({
            "number": current["number"],
            "previousNumber": previous["number"],
            "followingNumber": following["number"],
            "fromPosition": dict(current["position"]),
            "toPosition": {"x": point[0], "y": point[1]},
            "fromArcLength": current["_arcLength"],
            "toArcLength": arc,
            "arcWindow": {"from": lo, "to": hi},
            "perpendicularDistancePt": distance,
        })
        current["position"] = {"x": point[0], "y": point[1]}
        current["_arcLength"] = arc
    return corrections


def _is_china(track_object: dict) -> bool:
    location = (track_object.get("trackLocation") or "").lower()
    event_name = (track_object.get("eventOfficialName") or "").lower()
    return any("china" in field or "chinese" in field for field in (location, event_name))


def _numeric_value(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _matches_target_panel(number: str, target: str) -> bool:
    if number == target:
        return True
    number_value, target_value = _numeric_value(number), _numeric_value(target)
    return number_value is not None and number_value == target_value


def _validate_control_line(panels: list[dict], target_panel: str,
                            control_line_position: dict | None) -> dict:
    result = {
        "targetPanel": target_panel,
        "found": False,
        "matchesControlLine": None,
        "distancePt": None,
    }
    if control_line_position is None:
        return result

    match = next((p for p in panels if _matches_target_panel(p["number"], target_panel)), None)
    if match is None:
        return result

    result["found"] = True
    control_point = (control_line_position["x"], control_line_position["y"])
    panel_point = (match["position"]["x"], match["position"]["y"])
    distance = math.hypot(panel_point[0] - control_point[0], panel_point[1] - control_point[1])
    result["distancePt"] = distance
    result["matchesControlLine"] = distance <= VALIDATION_MATCH_TOL_PT
    return result


def extract_marshall_sectors(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    legend = track_object.get("legend")
    if not legend or "marshallPanelIcon" not in legend or "marshallPanelLabel" not in legend:
        raise ValueError(
            "extractMarshallSectors: trackObject.legend.marshallPanelIcon/marshallPanelLabel "
            "missing -- extract_legend must run before extract_marshall_sectors"
        )
    centerline = track_object.get("centerline")
    if not centerline:
        raise ValueError(
            "extractMarshallSectors: trackObject.centerline missing -- extract_centerline "
            "must run before extract_marshall_sectors"
        )

    icon_colour = legend["marshallPanelIcon"]["colour"]
    label_colour = legend["marshallPanelLabel"]["colour"]

    strings = [o for o in elements if _is_string_object(o)]
    curves = [o for o in elements if not _is_string_object(o)]

    borders, discarded_duplicate_borders = _find_panel_borders(elements, icon_colour)
    if not borders:
        raise ValueError(
            "extractMarshallSectors: no marshal-lights panel borders found matching "
            "legend.marshallPanelIcon's colour"
        )

    border_bbox_list = [b["bbox"] for b in borders]
    border_bboxes = {tuple(b["bbox"]) for b in borders}
    leader_pool = [
        o for o in curves
        if tuple(o["bbox"]) not in border_bboxes
        and _is_leader_dot_candidate(o, icon_colour)
        and not _is_contained_in_any_border(o["bbox"], border_bbox_list)
    ]

    centerline_points = _centerline_points(centerline)
    cum = _cumulative_arc_lengths(centerline_points)

    panels: list[dict] = []
    unresolved: list[dict] = []
    removed_ids: set[int] = {id(o) for o in discarded_duplicate_borders}

    for border in borders:
        border_bbox = border["bbox"]
        matched_labels = _match_label_strings(strings, border_bbox, label_colour)

        if not matched_labels:
            unresolved.append({"bbox": border_bbox, "reason": "no matching label string found"})
            continue

        number = "".join(s["text"].strip() for s in matched_labels)

        same_bbox_objs = [o for o in curves if o["bbox"] == border_bbox]
        fragments = _find_leader_dot_fragments(border_bbox, leader_pool)
        claimed_fragment_ids = {id(f) for f in fragments}
        leader_pool = [o for o in leader_pool if id(o) not in claimed_fragment_ids]
        raw_position = _resolve_dot_position(
            border_bbox, fragments, [s["bbox"] for s in matched_labels]
        )
        projection = _project_to_centerline(centerline_points, cum, raw_position)

        if number[:1].isdigit():
            panels.append({
                "number": number,
                "position": {"x": projection.point[0], "y": projection.point[1]},
                "rawPosition": {"x": raw_position[0], "y": raw_position[1]},
                "source": "leader-dot" if fragments else "panel-position",
                "_arcLength": projection.arc_length,
            })

        removed_ids.update(id(o) for o in same_bbox_objs)
        removed_ids.update(id(s) for s in matched_labels)
        removed_ids.update(id(f) for f in fragments)

    resnapped = _resnap_non_monotonic(panels, centerline_points, cum,
                                      _total_arc_length(centerline_points, cum))

    panels.sort(key=lambda p: p["_arcLength"])
    for panel in panels:
        del panel["_arcLength"]

    target_panel = CHINA_TARGET_PANEL if _is_china(track_object) else DEFAULT_TARGET_PANEL
    validation = _validate_control_line(panels, target_panel, track_object.get("controlLinePosition"))

    new_track_object = {**track_object, "marshallSector": panels, "marshallSectorValidation": validation}
    if unresolved:
        new_track_object["marshallSectorNotes"] = unresolved
    if resnapped:
        new_track_object["marshallSectorWarnings"] = [_resnap_warning(c) for c in resnapped]

    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
