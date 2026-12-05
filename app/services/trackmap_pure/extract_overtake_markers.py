"""Extract overtake markers."""

from __future__ import annotations

import math

from app.services.trackmap.checkered_flag_matcher import _colours_match
from app.services.trackmap.straight_mode_zone_extractor import (
    Point,
    _cumulative_arc_lengths,
    _project_to_centerline,
)
from app.services.trackmap.track_marker_extractor import (
    COLOUR_MATCH_TOL,
    MarkerCandidate,
    _build_candidates,
    _collect_marker_triangle_pool,
    _convex_hull,
    _dedup_points,
)

_ROLE_KEYS = {"OT-D": "detection", "OT-A": "activation"}

_NEAR_CONTROL_LINE_TOL_PT = 50.0


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _centerline_points(centerline: dict) -> list[Point]:
    points = [(p["x"], p["y"]) for p in centerline["points"]]
    if not points:
        raise ValueError("extractOvertakeMarkers: trackObject.centerline has no points")
    return points


def _font_weight(font: str | None) -> str:
    return "bold" if font and "bold" in font.lower() else "regular"


def _resolve_agreed_field(overtake_mode: dict, field_key: str, matcher, field_label: str):
    detection = overtake_mode.get("detection")
    activation = overtake_mode.get("activation")
    d_val = detection[field_key] if detection else None
    a_val = activation[field_key] if activation else None

    if d_val is None and a_val is None:
        raise ValueError(
            f"extractOvertakeMarkers: neither legend.overtakeMode.detection nor "
            f".activation carries a {field_label} -- extract_legend must run first and "
            f"resolve both OT-D/OT-A legend labels"
        )
    if d_val is not None and a_val is not None:
        if not matcher(d_val, a_val):
            raise ValueError(
                f"extractOvertakeMarkers: legend.overtakeMode.detection {field_label} "
                f"{d_val!r} disagrees with .activation {field_label} {a_val!r} -- "
                f"refusing to silently pick one"
            )
        return d_val
    return d_val if d_val is not None else a_val


def _resolve_overtake_style(overtake_mode: dict) -> tuple[object, str | None, str]:
    colour = _resolve_agreed_field(
        overtake_mode, "colour", lambda a, b: _colours_match(a, b, COLOUR_MATCH_TOL), "colour")
    font = _resolve_agreed_field(overtake_mode, "font", lambda a, b: a == b, "font")
    font_weight = _resolve_agreed_field(
        overtake_mode, "fontWeight", lambda a, b: a == b, "fontWeight")
    return colour, font, font_weight


def _style_matched_char_pool(strings: list[dict], colour: object, font: str | None,
                              font_weight: str) -> list[dict]:
    matched_strings = [
        s for s in strings
        if s.get("color") is not None
        and _colours_match(s["color"], colour, COLOUR_MATCH_TOL)
        and s.get("font") == font
        and _font_weight(s.get("font")) == font_weight
    ]
    pool = []
    for s in matched_strings:
        for ch in s.get("chars", []):
            if ch["text"].strip():
                pool.append({"text": ch["text"].strip().upper(), "bbox": ch["bbox"], "parent": s})
    return pool


def _char_centroid(ch: dict) -> Point:
    x0, y0, x1, y1 = ch["bbox"]
    return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)


def _convex_hull_of_group(tris: list) -> list[Point]:
    pts = _dedup_points([p for t in tris for p in t])
    return _convex_hull(pts)


def _orientation(a: Point, b: Point, c: Point) -> int:
    val = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if abs(val) < 1e-9:
        return 0
    return 1 if val > 0 else -1


def _on_segment(a: Point, b: Point, p: Point) -> bool:
    return (min(a[0], b[0]) - 1e-9 <= p[0] <= max(a[0], b[0]) + 1e-9
            and min(a[1], b[1]) - 1e-9 <= p[1] <= max(a[1], b[1]) + 1e-9)


def _segments_intersect(p1: Point, p2: Point, p3: Point, p4: Point) -> bool:
    o1, o2 = _orientation(p1, p2, p3), _orientation(p1, p2, p4)
    o3, o4 = _orientation(p3, p4, p1), _orientation(p3, p4, p2)
    if o1 != o2 and o3 != o4:
        return True
    if o1 == 0 and _on_segment(p1, p2, p3):
        return True
    if o2 == 0 and _on_segment(p1, p2, p4):
        return True
    if o3 == 0 and _on_segment(p3, p4, p1):
        return True
    if o4 == 0 and _on_segment(p3, p4, p2):
        return True
    return False


def _point_in_polygon(point: Point, polygon: list[Point]) -> bool:
    x, y = point
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            x_at_y = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < x_at_y:
                inside = not inside
    return inside


def _crosses_centerline(hull: list[Point], centerline_points: list[Point]) -> bool:
    if len(hull) < 3:
        return False
    n = len(centerline_points)
    m = len(hull)
    for i in range(n):
        a = centerline_points[i]
        b = centerline_points[(i + 1) % n]
        if _point_in_polygon(a, hull) or _point_in_polygon(b, hull):
            return True
        for j in range(m):
            if _segments_intersect(a, b, hull[j], hull[(j + 1) % m]):
                return True
    return False


def _find_crossing_candidates(elements: list[dict], colour: object,
                               centerline_points: list[Point]) -> list[MarkerCandidate]:
    curves = [obj for obj in elements if not _is_string_object(obj)]
    pool = _collect_marker_triangle_pool(curves, colour, COLOUR_MATCH_TOL, None, set(), None, None)
    candidates = _build_candidates(pool, centerline_points)
    return [c for c in candidates if _crosses_centerline(_convex_hull_of_group(c.tris), centerline_points)]


def _initial_nearest_marker_buckets(chars: list[dict], markers: list[MarkerCandidate]
                                     ) -> list[list[dict]]:
    buckets: list[list[dict]] = [[] for _ in markers]
    for ch in chars:
        centroid = _char_centroid(ch)
        distances = [math.hypot(centroid[0] - m.centroid[0], centroid[1] - m.centroid[1]) for m in markers]
        nearest_idx = min(range(len(markers)), key=lambda i: distances[i])
        buckets[nearest_idx].append(ch)
    return buckets


def _nearest_char_in_bucket(marker: MarkerCandidate, bucket: list[dict]) -> dict:
    return min(bucket, key=lambda ch: math.hypot(
        _char_centroid(ch)[0] - marker.centroid[0], _char_centroid(ch)[1] - marker.centroid[1]))


def _point_to_segment_distance(point: Point, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    px, py = point
    dx, dy = bx - ax, by - ay
    seg_len2 = dx * dx + dy * dy
    if seg_len2 < 1e-12:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len2))
    proj_x, proj_y = ax + t * dx, ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _assign_chars_to_lines(chars: list[dict], markers: list[MarkerCandidate]
                            ) -> tuple[list[list[dict]], list[str]]:
    if len(chars) < 2 * len(markers):
        return [[] for _ in markers], [
            f"only {len(chars)} colour+font+weight-matched character(s) found for "
            f"{len(markers)} marker(s) -- need at least one anchor character per marker"]

    initial_buckets = _initial_nearest_marker_buckets(chars, markers)
    if any(not bucket for bucket in initial_buckets):
        return [[] for _ in markers], [
            "at least one marker received zero characters in the initial nearest-marker "
            "pass -- cannot define its anchor line"]

    anchors = [_nearest_char_in_bucket(m, b) for m, b in zip(markers, initial_buckets)]
    segments = [(m.centroid, _char_centroid(a)) for m, a in zip(markers, anchors)]
    anchor_ids = {id(a) for a in anchors}

    groups: list[list[dict]] = [[a] for a in anchors]
    for ch in chars:
        if id(ch) in anchor_ids:
            continue
        centroid = _char_centroid(ch)
        distances = [_point_to_segment_distance(centroid, seg_a, seg_b) for seg_a, seg_b in segments]
        nearest_idx = min(range(len(segments)), key=lambda i: distances[i])
        groups[nearest_idx].append(ch)

    return groups, []


def _letter_counts(groups: list[list[dict]]) -> list[dict[str, int]]:
    return [{letter: sum(1 for ch in group if ch["text"] == letter) for letter in ("O", "T", "D", "A")}
            for group in groups]


def _validate_ot_groups(groups: list[list[dict]], markers: list[MarkerCandidate]
                         ) -> tuple[dict[str, MarkerCandidate], list[dict], list[str]]:
    letter_sets = [{ch["text"] for ch in group} for group in groups]
    counts = _letter_counts(groups)

    notes: list[str] = []
    for i, count in enumerate(counts):
        if count["O"] != 1 or count["T"] != 1:
            notes.append(
                f"marker at {markers[i].centroid}: expected exactly 1 'O' and 1 'T', found "
                f"O={count['O']} T={count['T']} (letters: {sorted(letter_sets[i])})")

    has_d = [count["D"] == 1 and count["A"] == 0 for count in counts]
    has_a = [count["A"] == 1 and count["D"] == 0 for count in counts]

    if notes:
        return {}, [], notes

    if sum(has_d) != 1 or sum(has_a) != 1:
        notes.append(
            f"expected exactly one marker with a single 'D' and the other with a single "
            f"'A', found D-counts={[c['D'] for c in counts]} A-counts={[c['A'] for c in counts]}")
        return {}, [], notes

    d_idx = has_d.index(True)
    a_idx = has_a.index(True)
    claimed_label_strings = list({
        id(ch["parent"]): ch["parent"] for group in groups for ch in group}.values())
    return {"OT-D": markers[d_idx], "OT-A": markers[a_idx]}, claimed_label_strings, notes


def _total_loop_length(centerline_points: list[Point], cum: list[float]) -> float:
    return cum[-1] + math.hypot(
        centerline_points[-1][0] - centerline_points[0][0],
        centerline_points[-1][1] - centerline_points[0][1])


def _build_forward_distance_fn(centerline_points: list[Point], cum: list[float],
                                direction_of_travel_deg: float, control_line_point: Point):
    total_length = _total_loop_length(centerline_points, cum)
    control_arc = _project_to_centerline(centerline_points, cum, control_line_point).arc_length

    n = len(centerline_points)
    idx = min(range(n), key=lambda i: math.hypot(
        centerline_points[i][0] - control_line_point[0], centerline_points[i][1] - control_line_point[1]))
    a = centerline_points[idx]
    b = centerline_points[(idx + 1) % n]
    forward_tangent_deg = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 360.0
    angle_diff = abs((forward_tangent_deg - direction_of_travel_deg + 180.0) % 360.0 - 180.0)
    forward_sign = 1.0 if angle_diff <= 90.0 else -1.0

    def forward_distance(point: Point) -> float:
        if total_length <= 0:
            return 0.0
        arc = _project_to_centerline(centerline_points, cum, point).arc_length
        return ((arc - control_arc) * forward_sign) % total_length

    return forward_distance, total_length


def _check_ordering(roles: dict[str, MarkerCandidate], centerline_points: list[Point],
                     cum: list[float], direction_of_travel_deg: float,
                     control_line_point: Point) -> list[str]:
    forward_distance, total_length = _build_forward_distance_fn(
        centerline_points, cum, direction_of_travel_deg, control_line_point)
    if total_length <= 0:
        return []

    d_forward = forward_distance(roles["OT-D"].centroid)
    a_forward = forward_distance(roles["OT-A"].centroid)

    def near_wraparound(dist: float) -> bool:
        return dist <= _NEAR_CONTROL_LINE_TOL_PT or dist >= total_length - _NEAR_CONTROL_LINE_TOL_PT

    if near_wraparound(d_forward) and near_wraparound(a_forward):
        return []

    if d_forward > a_forward:
        return [
            f"ordering violation: OT-D forward arc-distance from control line "
            f"({d_forward:.2f}pt) is greater than OT-A's ({a_forward:.2f}pt) -- expected "
            f"OT-D before OT-A along directionOfTravel ({direction_of_travel_deg:.2f} deg)"]
    return []


def _geometric_fallback_eligible(groups: list[list[dict]]
                                  ) -> tuple[bool, list[dict[str, int]], list[str]]:
    counts = _letter_counts(groups)
    notes: list[str] = []

    total_d = sum(c["D"] for c in counts)
    total_a = sum(c["A"] for c in counts)
    if total_d != 1 or total_a != 1:
        notes.append(
            f"geometric fallback not applicable: expected exactly one 'D' and one 'A' "
            f"character in total across both markers (a simple misattribution), found "
            f"D={total_d} A={total_a} in total -- this looks like a missing/duplicated role, "
            f"not a misattribution the geometric fallback can resolve")
        return False, counts, notes

    family_evidence = [c["O"] >= 1 or c["T"] >= 1 for c in counts]
    if not all(family_evidence):
        notes.append(
            "geometric fallback not applicable: at least one marker has no 'O' or 'T' "
            "character assigned to it at all, indicating a more fundamental identification "
            "failure than a D/A misattribution -- refusing to guess")
        return False, counts, notes

    return True, counts, notes


def _assign_roles_geometrically(markers: list[MarkerCandidate], centerline_points: list[Point],
                                 cum: list[float], direction_of_travel_deg: float,
                                 control_line_point: Point
                                 ) -> tuple[dict[str, MarkerCandidate], list[str]]:
    forward_distance, total_length = _build_forward_distance_fn(
        centerline_points, cum, direction_of_travel_deg, control_line_point)
    if total_length <= 0:
        return {}, ["geometric fallback failed: centerline has zero total length"]

    d0 = forward_distance(markers[0].centroid)
    d1 = forward_distance(markers[1].centroid)
    if d0 <= d1:
        nearer, farther = markers[0], markers[1]
        nearer_dist, farther_dist = d0, d1
    else:
        nearer, farther = markers[1], markers[0]
        nearer_dist, farther_dist = d1, d0

    direct_span = farther_dist - nearer_dist
    control_side_span = total_length - direct_span

    if abs(control_side_span - direct_span) < 1e-6:
        return {}, [
            f"geometric fallback failed: control line sits exactly equidistant between the "
            f"short and long arc between the two markers ({control_side_span:.4f}pt each) -- "
            f"refusing to guess which arc it is 'on'"]

    if control_side_span < direct_span:
        roles = {"OT-A": nearer, "OT-D": farther}
        arc_side = "short"
    else:
        roles = {"OT-D": nearer, "OT-A": farther}
        arc_side = "long"

    note = (
        f"geometric fallback applied (letter-based D/A split was ambiguous): control line "
        f"lies on the {arc_side} arc between the two OT markers (control-side arc "
        f"{control_side_span:.2f}pt, direct marker-to-marker arc {direct_span:.2f}pt) -- "
        f"resolved OT-D at {roles['OT-D'].centroid}, OT-A at {roles['OT-A'].centroid}")
    return roles, [note]


def extract_overtake_markers(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    legend = track_object.get("legend")
    if not legend or "overtakeMode" not in legend:
        raise ValueError(
            "extractOvertakeMarkers: trackObject.legend.overtakeMode missing -- "
            "extract_legend must run before extract_overtake_markers")
    centerline = track_object.get("centerline")
    if not centerline:
        raise ValueError(
            "extractOvertakeMarkers: trackObject.centerline missing -- extract_centerline "
            "must run before extract_overtake_markers")
    control_line_position = track_object.get("controlLinePosition")
    direction_of_travel = track_object.get("directionOfTravel")
    if not control_line_position or direction_of_travel is None:
        raise ValueError(
            "extractOvertakeMarkers: trackObject.controlLinePosition/directionOfTravel "
            "missing -- extract_direction must run before extract_overtake_markers")

    colour, font, font_weight = _resolve_overtake_style(legend["overtakeMode"])
    centerline_points = _centerline_points(centerline)
    cum = _cumulative_arc_lengths(centerline_points)

    strings = [obj for obj in elements if _is_string_object(obj)]
    crossing_markers = _find_crossing_candidates(elements, colour, centerline_points)

    overtake_markers: dict[str, dict | None] = {"detection": None, "activation": None}
    notes: list[str] = []

    if len(crossing_markers) != 2:
        notes.append(
            f"expected exactly 2 green marker candidates crossing the centerline, found "
            f"{len(crossing_markers)} (centroids: {[m.centroid for m in crossing_markers]})")
        new_track_object = {**track_object, "overtakeMarkers": overtake_markers,
                             "overtakeMarkerNotes": notes}
        return {"trackObject": new_track_object, "elementsObject": list(elements)}

    char_pool = _style_matched_char_pool(strings, colour, font, font_weight)
    groups, assign_notes = _assign_chars_to_lines(char_pool, crossing_markers)
    notes.extend(assign_notes)

    claimed_label_strings: list[dict] = []
    claimed_tris: set = set()
    control_point = (control_line_position["x"], control_line_position["y"])

    if not assign_notes:
        roles, claimed_label_strings, validation_notes = _validate_ot_groups(groups, crossing_markers)
        notes.extend(validation_notes)

        if not roles:
            eligible, _counts, fallback_notes = _geometric_fallback_eligible(groups)
            if eligible:
                roles, geo_notes = _assign_roles_geometrically(
                    crossing_markers, centerline_points, cum, direction_of_travel, control_point)
                notes.extend(geo_notes)
                if roles:
                    claimed_label_strings = list({
                        id(ch["parent"]): ch["parent"] for group in groups for ch in group
                    }.values())
            else:
                notes.extend(fallback_notes)
        else:
            notes.extend(_check_ordering(roles, centerline_points, cum, direction_of_travel, control_point))

        if roles:
            for role, candidate in roles.items():
                projection = _project_to_centerline(centerline_points, cum, candidate.centroid)
                overtake_markers[_ROLE_KEYS[role]] = {
                    "position": {"x": projection.point[0], "y": projection.point[1]},
                    "rawCentroid": {"x": candidate.centroid[0], "y": candidate.centroid[1]},
                    "source": "detected",
                }
                claimed_tris.update(tuple(t) for t in candidate.tris)

    tri_to_obj: dict = {}
    for obj in elements:
        if not _is_string_object(obj) and len(obj.get("pts", [])) == 3:
            tri_to_obj[tuple(tuple(p) for p in obj["pts"])] = obj

    removed_ids = {id(tri_to_obj[t]) for t in claimed_tris if t in tri_to_obj}
    removed_ids |= {id(s) for s in claimed_label_strings}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    new_track_object = {**track_object, "overtakeMarkers": overtake_markers}
    if notes:
        new_track_object["overtakeMarkerNotes"] = notes

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
