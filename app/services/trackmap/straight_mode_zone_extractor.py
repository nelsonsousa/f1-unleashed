"""Straight mode zone extractor."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

from app.services.trackmap.centerline_extractor import Point, Triangle, extract_black_triangle_family
from app.services.trackmap.centerline_extractor_v4 import extract_v4_from_black_triangles
from app.services.trackmap.checkered_flag_matcher import _colours_match, _legend_exclusion_bbox
from app.services.trackmap.legend_style_extractor import extract_straight_mode_zones
from app.services.trackmap.page_object_extractor import find_circuit_data_panel_bbox, find_legend
from app.services.trackmap.track_marker_extractor import _resolve_control_line_via_pole

BBox = tuple[float, float, float, float]

COLOUR_MATCH_TOL = 0.02

SM_FOOTER_Y_MAX = 100.0

RED_ON_CENTERLINE_TOL_PT = 0.5

TICK_ON_CENTERLINE_TOL_PT = 2.0
TICK_PERPENDICULARITY_TOL_DEG = 30.0

TICK_RAIL_END_MATCH_TOL_PT = 15.0

SM_LABEL_MAX_DISTANCE_PT = 100.0

SM_LABEL_FONT_MARKERS = ("formula1", "bold")

SM_LABEL_DIGIT_RE = re.compile(r"[1-5]")

SM_LABEL_LETTERS = ("S", "M", "A")

CONTROL_LINE_SNAP_TOL_PT = 2.0

RAIL_FRAGMENT_MERGE_GAP_PT = 20.0
RAIL_END_REORDER_TRIANGLES = 4


def _outside_bbox(bbox: BBox, exclude: BBox | None) -> bool:
    if exclude is None:
        return True
    bx0, by0, bx1, by1 = exclude
    x0, y0, x1, y1 = bbox
    return x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1


def _bbox_of_tris(tris: list[Triangle]) -> BBox:
    xs = [p[0] for t in tris for p in t]
    ys = [p[1] for t in tris for p in t]
    return (min(xs), min(ys), max(xs), max(ys))


def _dedup_points(pts: list[Point], tol: float = 1e-6) -> list[Point]:
    uniq: list[Point] = []
    for p in pts:
        if not any(math.hypot(p[0] - q[0], p[1] - q[1]) < tol for q in uniq):
            uniq.append(p)
    return uniq


def _centroid(pts: list[Point]) -> Point:
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _cumulative_arc_lengths(centerline: list[Point]) -> list[float]:
    n = len(centerline)
    cum = [0.0] * n
    for i in range(1, n):
        a, b = centerline[i - 1], centerline[i]
        cum[i] = cum[i - 1] + math.hypot(b[0] - a[0], b[1] - a[1])
    return cum


@dataclass
class CenterlineProjection:
    point: Point
    arc_length: float
    perpendicular_distance: float
    signed_perpendicular_distance: float
    tangent_angle_deg: float


def _project_to_centerline(centerline: list[Point], cum: list[float], point: Point
                            ) -> CenterlineProjection:
    n = len(centerline)
    best: CenterlineProjection | None = None
    for i in range(n):
        a = centerline[i]
        b = centerline[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        seg_len2 = dx * dx + dy * dy
        seg_len = math.sqrt(seg_len2)
        if seg_len2 < 1e-12:
            t = 0.0
        else:
            t = ((point[0] - a[0]) * dx + (point[1] - a[1]) * dy) / seg_len2
            t = max(0.0, min(1.0, t))
        proj = (a[0] + t * dx, a[1] + t * dy)
        dist = math.hypot(point[0] - proj[0], point[1] - proj[1])
        if seg_len > 1e-9:
            cross = dx * (point[1] - a[1]) - dy * (point[0] - a[0])
            signed = cross / seg_len
            tangent = math.degrees(math.atan2(dy, dx)) % 180.0
        else:
            signed = 0.0
            tangent = 0.0
        arc = cum[i] + t * seg_len
        if best is None or dist < best.perpendicular_distance:
            best = CenterlineProjection(point=proj, arc_length=arc, perpendicular_distance=dist,
                                         signed_perpendicular_distance=signed,
                                         tangent_angle_deg=tangent)
    assert best is not None
    return best


VERTEX_SHARE_TOL = 1.0


def _shares_any_vertex(t1: Triangle, t2: Triangle, tol: float = VERTEX_SHARE_TOL) -> bool:
    return any(math.hypot(p[0] - q[0], p[1] - q[1]) < tol for p in t1 for q in t2)


def _colour_triangle_components(curves: list[dict], colour: object, legend_bbox: BBox | None,
                                 panel_bbox: BBox | None) -> list[list[Triangle]]:
    indexed: list[tuple[int, Triangle]] = []
    for idx, c in enumerate(curves):
        if c["type"] != "LTCurve" or not c["fill"] or len(c["pts"]) != 3:
            continue
        if not _colours_match(c["non_stroking_color"], colour, COLOUR_MATCH_TOL):
            continue
        if not _outside_bbox(c["bbox"], legend_bbox):
            continue
        if not _outside_bbox(c["bbox"], panel_bbox):
            continue
        if c["bbox"][3] < SM_FOOTER_Y_MAX:
            continue
        indexed.append((idx, tuple(tuple(p) for p in c["pts"])))

    indexed.sort(key=lambda pair: pair[0])
    components: list[list[Triangle]] = []
    prev_tri: Triangle | None = None
    for _idx, tri in indexed:
        if prev_tri is not None and _shares_any_vertex(prev_tri, tri):
            components[-1].append(tri)
        else:
            components.append([tri])
        prev_tri = tri
    return components


@dataclass
class RailInfo:
    tris: list[Triangle] = field(repr=False)
    bbox: BBox
    n_triangles: int
    max_perp_distance: float
    median_signed_offset: float
    max_offset_deviation_from_median: float
    end1_arc: float
    end1_point: Point
    end2_arc: float
    end2_point: Point
    span: float


def _triangle_centroid(t: Triangle) -> Point:
    return ((t[0][0] + t[1][0] + t[2][0]) / 3, (t[0][1] + t[1][1] + t[2][1]) / 3)


def _short_arc_span(total_length: float, arc_a: float, arc_b: float) -> float:
    raw = abs(arc_b - arc_a)
    return min(raw, total_length - raw)


def _rail_info(component: list[Triangle], centerline: list[Point], cum: list[float],
               total_length: float) -> RailInfo:
    pts = [_triangle_centroid(t) for t in component]
    projections = [_project_to_centerline(centerline, cum, p) for p in pts]
    dists = [pr.perpendicular_distance for pr in projections]
    signed = [pr.signed_perpendicular_distance for pr in projections]
    signed_sorted = sorted(signed)
    median_signed = signed_sorted[len(signed_sorted) // 2]
    max_dev = max(abs(s - median_signed) for s in signed)

    end1, end2 = projections[0], projections[-1]

    return RailInfo(
        tris=component,
        bbox=_bbox_of_tris(component),
        n_triangles=len(component),
        max_perp_distance=max(dists),
        median_signed_offset=median_signed,
        max_offset_deviation_from_median=max_dev,
        end1_arc=end1.arc_length, end1_point=end1.point,
        end2_arc=end2.arc_length, end2_point=end2.point,
        span=_short_arc_span(total_length, end1.arc_length, end2.arc_length),
    )


@dataclass
class TickInfo:
    tris: list[Triangle] = field(repr=False)
    centroid: Point
    length: float
    axis_angle_deg: float
    on_centerline_distance: float
    centerline_point: Point
    perpendicular_deviation_deg: float
    is_genuine: bool


def _perp_deviation_deg(axis_angle: float, tangent_angle: float) -> float:
    diff = abs(axis_angle - tangent_angle) % 180.0
    diff = min(diff, 180.0 - diff)
    return abs(diff - 90.0)


def _tick_info(component: list[Triangle], centerline: list[Point], cum: list[float]) -> TickInfo:
    pts = _dedup_points([p for t in component for p in t])
    centroid = _centroid(pts)
    proj = _project_to_centerline(centerline, cum, centroid)

    length = 0.0
    axis_angle = proj.tangent_angle_deg
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            d = math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1])
            if d > length:
                length = d
                axis_angle = math.degrees(math.atan2(pts[j][1] - pts[i][1],
                                                       pts[j][0] - pts[i][0])) % 180.0

    deviation = _perp_deviation_deg(axis_angle, proj.tangent_angle_deg)
    genuine = (proj.perpendicular_distance <= TICK_ON_CENTERLINE_TOL_PT
               and deviation <= TICK_PERPENDICULARITY_TOL_DEG)

    return TickInfo(
        tris=component, centroid=centroid, length=length, axis_angle_deg=axis_angle,
        on_centerline_distance=proj.perpendicular_distance, centerline_point=proj.point,
        perpendicular_deviation_deg=deviation, is_genuine=genuine,
    )


@dataclass
class SMZoneResult:
    colour: str
    rails: list[RailInfo] = field(repr=False)
    start_point: Point | None
    end_point: Point | None
    start_resolved: bool
    start_tick_anomaly: bool
    end_far_apart_distance: float | None
    matched_tick: TickInfo | None
    label: str | None
    label_distance: float | None
    notes: list[str] = field(default_factory=list)


def _match_tick_to_rail_end(ticks: list[TickInfo], rail: RailInfo
                             ) -> tuple[str | None, TickInfo | None, bool, list[str]]:
    end1_matches = [t for t in ticks if t.is_genuine and math.hypot(
        t.centerline_point[0] - rail.end1_point[0],
        t.centerline_point[1] - rail.end1_point[1]) <= TICK_RAIL_END_MATCH_TOL_PT]
    end2_matches = [t for t in ticks if t.is_genuine and math.hypot(
        t.centerline_point[0] - rail.end2_point[0],
        t.centerline_point[1] - rail.end2_point[1]) <= TICK_RAIL_END_MATCH_TOL_PT]

    if end1_matches and end2_matches:
        return "end1", end1_matches[0], True, [
            f"tick found at BOTH ends of this rail -- reporting end1 (the component's "
            f"own first triangle) as start, per no stated rule for this anomaly; "
            f"flagged, not explained (matches the italy zone A4 anomaly noted in this "
            f"module's own investigation)."]
    if end1_matches:
        return "end1", end1_matches[0], False, []
    if end2_matches:
        return "end2", end2_matches[0], False, []
    return None, None, False, [
        "no cross-tick matched either end of this rail within "
        f"{TICK_RAIL_END_MATCH_TOL_PT}pt -- start point cannot be resolved from a tick; "
        "reporting both raw ends without picking one as 'start'."]


def _rail_side(signed_offset: float) -> int:
    if abs(signed_offset) <= RED_ON_CENTERLINE_TOL_PT:
        return 0
    return 1 if signed_offset > 0 else -1


def _merge_rail_fragments(components: list[list[Triangle]], centerline: list[Point],
                           cum: list[float], total_length: float) -> list[list[Triangle]]:
    fragments = []
    for idx, comp in enumerate(components):
        if len(comp) == 2 and _tick_info(comp, centerline, cum).is_genuine:
            continue
        first = _project_to_centerline(centerline, cum, _triangle_centroid(comp[0]))
        last = _project_to_centerline(centerline, cum, _triangle_centroid(comp[-1]))
        delta = _unwrap_delta(total_length, last.arc_length - first.arc_length)
        start_arc = first.arc_length if delta >= 0 else last.arc_length
        tris = comp if delta >= 0 else comp[::-1]
        fragments.append({"idx": idx, "lo": start_arc % total_length, "len": abs(delta),
                          "side": _rail_side(first.signed_perpendicular_distance), "tris": tris})

    clusters: list[list[dict]] = []
    for side in (1, -1, 0):
        group = sorted((f for f in fragments if f["side"] == side), key=lambda f: f["lo"])
        if len(group) < 2:
            continue
        links = []
        for i, frag in enumerate(group):
            nxt = group[(i + 1) % len(group)]
            gap = _unwrap_delta(total_length, nxt["lo"] - (frag["lo"] + frag["len"]))
            links.append(abs(gap) <= RAIL_FRAGMENT_MERGE_GAP_PT)
        if all(links):
            continue
        start = next(i for i in range(len(group)) if not links[i - 1])
        ordered = group[start:] + group[:start]
        current = [ordered[0]]
        for k in range(1, len(ordered)):
            if links[(start + k - 1) % len(group)]:
                current.append(ordered[k])
            else:
                clusters.append(current)
                current = [ordered[k]]
        clusters.append(current)

    merged = {}
    absorbed = set()
    for cluster in clusters:
        if len(cluster) < 2:
            continue
        tris = [t for f in cluster for t in f["tris"]]
        k = min(RAIL_END_REORDER_TRIANGLES, len(tris) // 2)
        ref = cluster[0]["lo"]

        def along(t: Triangle) -> float:
            arc = _project_to_centerline(centerline, cum, _triangle_centroid(t)).arc_length
            return _unwrap_delta(total_length, arc - ref)

        tris = (sorted(tris[:k], key=along) + tris[k:len(tris) - k]
                + sorted(tris[len(tris) - k:], key=along))
        merged[min(f["idx"] for f in cluster)] = tris
        absorbed.update(f["idx"] for f in cluster)

    out = []
    for idx, comp in enumerate(components):
        if idx in merged:
            out.append(merged[idx])
        elif idx not in absorbed:
            out.append(comp)
    return out


def _build_red_zones(red_components: list[list[Triangle]], centerline: list[Point],
                      cum: list[float], total_length: float) -> tuple[list[SMZoneResult], list[dict]]:
    rails = [_rail_info(c, centerline, cum, total_length) for c in red_components if len(c) > 2]
    tick_components = [c for c in red_components if len(c) == 2]
    ticks = [_tick_info(c, centerline, cum) for c in tick_components]

    genuine_rails = [r for r in rails if r.max_perp_distance <= RED_ON_CENTERLINE_TOL_PT]
    excluded = [
        {"n_triangles": r.n_triangles, "bbox": r.bbox, "max_perp_distance": r.max_perp_distance,
         "reason": f"max perpendicular distance to centreline {r.max_perp_distance:.3f}pt "
                    f"exceeds the on-centreline tolerance ({RED_ON_CENTERLINE_TOL_PT}pt) -- "
                    f"not treated as a genuine straight-mode zone rail (e.g. italy's A1 "
                    f"pit-exit branch, per the human's ruling that it 'doesn't count')"}
        for r in rails if r.max_perp_distance > RED_ON_CENTERLINE_TOL_PT
    ]

    zones = []
    for rail in genuine_rails:
        which_end, tick, anomaly, notes = _match_tick_to_rail_end(ticks, rail)
        if which_end == "end1":
            start, end = rail.end1_point, rail.end2_point
        elif which_end == "end2":
            start, end = rail.end2_point, rail.end1_point
        else:
            start, end = None, None
        zones.append(SMZoneResult(
            colour="red", rails=[rail], start_point=start, end_point=end,
            start_resolved=which_end is not None, start_tick_anomaly=anomaly,
            end_far_apart_distance=None, matched_tick=tick, label=None, label_distance=None,
            notes=notes + ([] if which_end is not None else
                            [f"rail ends (unresolved which is start): "
                             f"{rail.end1_point} / {rail.end2_point}"]),
        ))
    return zones, excluded


def _unwrap_delta(total_length: float, raw_delta: float) -> float:
    d = raw_delta % total_length
    return d - total_length if d > total_length / 2 else d


def _rail_own_arc_range(total_length: float, rail: RailInfo) -> tuple[float, float]:
    a1 = rail.end1_arc
    a2 = rail.end1_arc + _unwrap_delta(total_length, rail.end2_arc - rail.end1_arc)
    return (a1, a2) if a1 <= a2 else (a2, a1)


def _rail_arc_endpoints_near(total_length: float, ref_arc: float, rail: RailInfo
                              ) -> tuple[float, float]:
    a1, a2 = _rail_own_arc_range(total_length, rail)
    mid = (a1 + a2) / 2
    k = round((ref_arc - mid) / total_length)
    shift = k * total_length
    return a1 + shift, a2 + shift


def _rail_arc_distance(total_length: float, ref_arc: float, rail: RailInfo) -> float:
    a1, a2 = _rail_arc_endpoints_near(total_length, ref_arc, rail)
    if a1 <= ref_arc <= a2:
        return 0.0
    return min(abs(ref_arc - a1), abs(ref_arc - a2))


def _pair_blue_rails(rails: list[RailInfo], total_length: float, centerline: list[Point],
                      cum: list[float], labels: list[tuple[str, dict]]
                      ) -> tuple[list[tuple[str, RailInfo, RailInfo]], list[dict]]:
    positive = [r for r in rails if r.median_signed_offset > 0]
    negative = [r for r in rails if r.median_signed_offset < 0]

    label_positions = [
        (lbl_id, _project_to_centerline(centerline, cum, _label_centroid(group)).arc_length)
        for lbl_id, group in labels
    ]

    def assign_side(side_rails: list[RailInfo]) -> dict[int, RailInfo]:
        n_labels = len(label_positions)
        n_rails = len(side_rails)
        if n_labels == 0 or n_rails == 0:
            return {}
        size = max(n_labels, n_rails)
        sentinel = SM_LABEL_MAX_DISTANCE_PT * 10.0
        cost = np.full((size, size), sentinel, dtype=float)
        for i, (_lbl_id, label_arc) in enumerate(label_positions):
            for j, rail in enumerate(side_rails):
                cost[i, j] = _rail_arc_distance(total_length, label_arc, rail)
        row_idx, col_idx = linear_sum_assignment(cost)
        assignment: dict[int, RailInfo] = {}
        for r, c in zip(row_idx, col_idx):
            if r < n_labels and c < n_rails and cost[r, c] <= SM_LABEL_MAX_DISTANCE_PT:
                assignment[r] = side_rails[c]
        return assignment

    pos_assignment = assign_side(positive)
    neg_assignment = assign_side(negative)

    pairs: list[tuple[str, RailInfo, RailInfo]] = []
    unresolved: list[dict] = []
    for i, (lbl_id, label_arc) in enumerate(label_positions):
        pos_rail = pos_assignment.get(i)
        neg_rail = neg_assignment.get(i)
        if pos_rail is not None and neg_rail is not None:
            pairs.append((lbl_id, pos_rail, neg_rail))
        else:
            missing_sides = []
            if pos_rail is None:
                missing_sides.append("positive-offset side")
            if neg_rail is None:
                missing_sides.append("negative-offset side")
            unresolved.append({
                "label": lbl_id, "label_arc": label_arc,
                "reason": f"no candidate blue rail found within {SM_LABEL_MAX_DISTANCE_PT}pt "
                          f"arc distance on this label's {' and '.join(missing_sides)}"})

    return pairs, unresolved


def _build_blue_zones(blue_components: list[list[Triangle]], centerline: list[Point],
                       cum: list[float], total_length: float, labels: list[tuple[str, dict]]
                       ) -> tuple[list[SMZoneResult], list[dict]]:
    rails = [_rail_info(c, centerline, cum, total_length) for c in blue_components if len(c) > 2]
    tick_components = [c for c in blue_components if len(c) == 2]
    ticks = [_tick_info(c, centerline, cum) for c in tick_components]

    pairs, unresolved = _pair_blue_rails(rails, total_length, centerline, cum, labels)
    label_lookup = {lbl_id: group for lbl_id, group in labels}

    zones = []
    for lbl_id, rail_a, rail_b in pairs:
        end_a, tick_a, anomaly_a, notes_a = _match_tick_to_rail_end(ticks, rail_a)
        end_b, tick_b, anomaly_b, notes_b = _match_tick_to_rail_end(ticks, rail_b)

        notes = list(notes_a) + list(notes_b)
        matched_tick = tick_a or tick_b
        anomaly = anomaly_a or anomaly_b

        if end_a is not None:
            start_a, far_a = (rail_a.end1_point, rail_a.end2_point) \
                if end_a == "end1" else (rail_a.end2_point, rail_a.end1_point)
        else:
            start_a, far_a = None, None
        if end_b is not None:
            start_b, far_b = (rail_b.end1_point, rail_b.end2_point) \
                if end_b == "end1" else (rail_b.end2_point, rail_b.end1_point)
        else:
            start_b, far_b = None, None

        if start_a is not None and start_b is not None:
            start = (
                (start_a[0] + start_b[0]) / 2, (start_a[1] + start_b[1]) / 2)
            start_resolved = True
        elif start_a is not None:
            start, start_resolved = start_a, True
            notes.append("only rail A's tick matched -- using it alone for the pair's start")
        elif start_b is not None:
            start, start_resolved = start_b, True
            notes.append("only rail B's tick matched -- using it alone for the pair's start")
        else:
            start, start_resolved = None, False

        end_far_apart = None
        if far_a is not None and far_b is not None:
            end_far_apart = math.hypot(far_a[0] - far_b[0], far_a[1] - far_b[1])
            end = ((far_a[0] + far_b[0]) / 2, (far_a[1] + far_b[1]) / 2)
        else:
            end = far_a or far_b

        zone = SMZoneResult(
            colour="blue", rails=[rail_a, rail_b], start_point=start, end_point=end,
            start_resolved=start_resolved, start_tick_anomaly=anomaly,
            end_far_apart_distance=end_far_apart, matched_tick=matched_tick,
            label=lbl_id, label_distance=None, notes=notes,
        )
        ref = _zone_reference_point(zone)
        label_centroid = _label_centroid(label_lookup[lbl_id])
        zone.label_distance = math.hypot(ref[0] - label_centroid[0], ref[1] - label_centroid[1])
        zones.append(zone)
    return zones, unresolved


def _is_sm_label_font(font: str) -> bool:
    lowered = font.lower()
    return all(marker in lowered for marker in SM_LABEL_FONT_MARKERS)


def _bbox_centroid(bbox: BBox) -> Point:
    x0, y0, x1, y1 = bbox
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def _union_bbox(bboxes: list[BBox]) -> BBox:
    return (min(b[0] for b in bboxes), min(b[1] for b in bboxes),
            max(b[2] for b in bboxes), max(b[3] for b in bboxes))


def _string_chars(s: dict) -> list[dict]:
    return s.get("chars") or [{"text": s["text"], "bbox": s["bbox"]}]


SM_LABEL_REQUIRED_KINDS = frozenset({"S", "M", "A", "digit"})
SM_LABEL_DASH_KIND = "dash"


def _sm_label_char_pool(strings: list[dict], colour: object, legend_bbox: BBox | None,
                         panel_bbox: BBox | None) -> list[dict]:
    pool: list[dict] = []
    for s in strings:
        if not (_outside_bbox(s["bbox"], legend_bbox) and _outside_bbox(s["bbox"], panel_bbox)
                and s.get("color") is not None
                and _colours_match(s["color"], colour, COLOUR_MATCH_TOL)
                and _is_sm_label_font(s.get("font", ""))):
            continue
        for c in _string_chars(s):
            text = c["text"]
            if text in SM_LABEL_LETTERS:
                kind = text
            elif SM_LABEL_DIGIT_RE.fullmatch(text):
                kind = "digit"
            elif text == "-":
                kind = SM_LABEL_DASH_KIND
            else:
                continue
            pool.append({"text": text, "kind": kind, "centroid": _bbox_centroid(tuple(c["bbox"])),
                         "parent": s})
    return pool


def _walk_label_chain(start: Point, pool: list[dict]) -> tuple[str | None, list[dict]]:
    used: set[int] = set()
    claimed_kinds: set[str] = set()
    claimed: list[dict] = []
    current = start
    digit_value: str | None = None
    while not SM_LABEL_REQUIRED_KINDS <= claimed_kinds:
        remaining = [c for c in pool if id(c) not in used]
        if not remaining:
            break
        nearest = min(remaining, key=lambda c: math.hypot(
            current[0] - c["centroid"][0], current[1] - c["centroid"][1]))
        if nearest["kind"] in claimed_kinds:
            break
        claimed_kinds.add(nearest["kind"])
        claimed.append(nearest)
        used.add(id(nearest))
        current = nearest["centroid"]
        if nearest["kind"] == "digit":
            digit_value = nearest["text"]
    return digit_value, claimed


def _dedup_parents(claimed: list[dict]) -> list[dict]:
    seen: set[int] = set()
    out: list[dict] = []
    for c in claimed:
        parent = c["parent"]
        if id(parent) not in seen:
            seen.add(id(parent))
            out.append(parent)
    return out


def _rail_anchor_point(tris: list[Triangle]) -> Point:
    return _centroid([_triangle_centroid(t) for t in tris])


def _rail_start_anchor(rail: RailInfo, ticks: list[TickInfo]) -> Point:
    _, tick, _anomaly, _notes = _match_tick_to_rail_end(ticks, rail)
    if tick is not None:
        return tick.centroid
    return _rail_anchor_point(rail.tris)


def _resolve_red_zone_labels(zones: list["SMZoneResult"], char_pool: list[dict]
                              ) -> list[tuple[str, dict]]:
    labels: list[tuple[str, dict]] = []
    for zone in sorted(zones, key=_zone_reference_point):
        anchor = _zone_reference_point(zone)
        digit, claimed = _walk_label_chain(anchor, char_pool)
        if digit is None:
            zone.notes.append("rail-anchored character chain found no qualifying SM label")
            continue
        zone.label = digit
        zone.label_distance = math.hypot(anchor[0] - claimed[0]["centroid"][0],
                                          anchor[1] - claimed[0]["centroid"][1])
        members = _dedup_parents(claimed)
        bbox = _union_bbox([tuple(m["bbox"]) for m in members])
        labels.append((digit, {"text": digit, "bbox": bbox, "members": members}))
    return labels


def _resolve_blue_rail_labels(blue_components: list[list[Triangle]], centerline: list[Point],
                               cum: list[float], total_length: float, char_pool: list[dict]
                               ) -> list[tuple[str, dict]]:
    rail_tris = [c for c in blue_components if len(c) > 2]
    rails = [_rail_info(c, centerline, cum, total_length) for c in rail_tris]
    tick_components = [c for c in blue_components if len(c) == 2]
    ticks = [_tick_info(c, centerline, cum) for c in tick_components]

    resolved: dict[str, list[dict]] = {}
    for rail in sorted(rails, key=lambda r: _rail_start_anchor(r, ticks)):
        anchor = _rail_start_anchor(rail, ticks)
        digit, claimed = _walk_label_chain(anchor, char_pool)
        if digit is None:
            continue
        resolved.setdefault(digit, []).extend(claimed)
    labels: list[tuple[str, dict]] = []
    for digit, claimed in resolved.items():
        members = _dedup_parents(claimed)
        bbox = _union_bbox([tuple(m["bbox"]) for m in members])
        labels.append((digit, {"text": digit, "bbox": bbox, "members": members}))
    return labels


def _sweep_unclaimed_digit_labels(char_pool: list[dict], claimed_parent_ids: set[int]
                                   ) -> list[dict]:
    extra: list[dict] = []
    handled_char_ids: set[int] = set()
    for c in char_pool:
        if c["kind"] != "digit" or id(c) in handled_char_ids:
            continue
        if id(c["parent"]) in claimed_parent_ids:
            continue
        _digit, claimed = _walk_label_chain(c["centroid"], char_pool)
        for cc in claimed:
            handled_char_ids.add(id(cc))
        extra.extend(_dedup_parents(claimed))
    return extra


def _sm_label_claimed_members(labels: list[tuple[str, dict]]) -> list[dict]:
    return [s for _zone_id, group in labels for s in group["members"]]


def _label_centroid(g: dict) -> Point:
    x0, y0, x1, y1 = g["bbox"]
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def _zone_reference_point(zone: SMZoneResult) -> Point:
    if zone.matched_tick is not None:
        return zone.matched_tick.centroid
    return _centroid([p for r in zone.rails for t in r.tris for p in t])


@dataclass
class CountCheck:
    red_found: int
    panel_normal_grip_zone_count: int
    red_matches_panel: bool
    blue_found: int
    panel_low_grip_zone_count: int
    blue_matches_panel: bool


@dataclass
class StraightModeZonesResult:
    slug: str
    normal_grip_colour: object
    low_grip_colour: object
    red_zones: list[SMZoneResult]
    red_excluded: list[dict]
    blue_zones: list[SMZoneResult]
    blue_unpaired: list[dict]
    count_check: CountCheck
    claimed_label_strings: list[dict] = field(default_factory=list)


def _snap_zone_points_to_control_line(zones: list[SMZoneResult], control_point: Point) -> None:
    for zone in zones:
        for attr in ("start_point", "end_point"):
            point = getattr(zone, attr)
            if point is None:
                continue
            distance = math.hypot(point[0] - control_point[0], point[1] - control_point[1])
            if distance <= CONTROL_LINE_SNAP_TOL_PT:
                setattr(zone, attr, control_point)
                zone.notes.append(
                    f"{attr} snapped to control line (was {distance:.3f}pt away, "
                    f"tolerance {CONTROL_LINE_SNAP_TOL_PT}pt)")


def extract_straight_mode_zones_geometry(strings: list[dict], curves: list[dict],
                                          slug: str) -> StraightModeZonesResult:
    anchor, legend_strings, _legend_curves = find_legend(strings, curves)
    zone_colours = extract_straight_mode_zones(strings, legend_strings)
    normal_colour = zone_colours["normal_grip_colour"]
    low_colour = zone_colours["low_grip_colour"]

    legend_bbox = _legend_exclusion_bbox(strings, curves)
    panel_bbox = find_circuit_data_panel_bbox(strings)

    black = extract_black_triangle_family(curves)
    v4 = extract_v4_from_black_triangles(black, slug)
    centerline = v4.even_centerline or v4.odd_centerline
    cum = _cumulative_arc_lengths(centerline)
    total_length = (cum[-1] + math.hypot(centerline[0][0] - centerline[-1][0],
                                          centerline[0][1] - centerline[-1][1])
                    if centerline else 0.0)

    red_zones: list[SMZoneResult] = []
    red_excluded: list[dict] = []
    blue_zones: list[SMZoneResult] = []
    blue_unpaired: list[dict] = []
    claimed_label_strings: list[dict] = []

    if normal_colour is not None and centerline:
        red_components = _merge_rail_fragments(
            _colour_triangle_components(curves, normal_colour, legend_bbox, panel_bbox),
            centerline, cum, total_length)
        red_zones, red_excluded = _build_red_zones(red_components, centerline, cum, total_length)
        red_char_pool = _sm_label_char_pool(strings, normal_colour, legend_bbox, panel_bbox)
        red_labels = _resolve_red_zone_labels(red_zones, red_char_pool)
        red_claimed = _sm_label_claimed_members(red_labels)
        red_claimed += _sweep_unclaimed_digit_labels(
            red_char_pool, {id(s) for s in red_claimed})
        claimed_label_strings += red_claimed

    if low_colour is not None and centerline:
        blue_components = _merge_rail_fragments(
            _colour_triangle_components(curves, low_colour, legend_bbox, panel_bbox),
            centerline, cum, total_length)
        blue_char_pool = _sm_label_char_pool(strings, low_colour, legend_bbox, panel_bbox)
        blue_labels = _resolve_blue_rail_labels(
            blue_components, centerline, cum, total_length, blue_char_pool)
        blue_zones, blue_unpaired = _build_blue_zones(
            blue_components, centerline, cum, total_length, blue_labels)
        blue_claimed = _sm_label_claimed_members(blue_labels)
        blue_claimed += _sweep_unclaimed_digit_labels(
            blue_char_pool, {id(s) for s in blue_claimed})
        claimed_label_strings += blue_claimed

    if centerline:
        control_line_position = _resolve_control_line_via_pole(strings, curves, slug, centerline)
        if control_line_position.resolved:
            _snap_zone_points_to_control_line(red_zones, control_line_position.resolved_position)
            _snap_zone_points_to_control_line(blue_zones, control_line_position.resolved_position)

    count_check = CountCheck(
        red_found=len(red_zones),
        panel_normal_grip_zone_count=zone_colours["normal_grip_zone_count"],
        red_matches_panel=len(red_zones) == zone_colours["normal_grip_zone_count"],
        blue_found=len(blue_zones),
        panel_low_grip_zone_count=zone_colours["low_grip_zone_count"],
        blue_matches_panel=len(blue_zones) == zone_colours["low_grip_zone_count"],
    )

    return StraightModeZonesResult(
        slug=slug, normal_grip_colour=normal_colour, low_grip_colour=low_colour,
        red_zones=red_zones, red_excluded=red_excluded,
        blue_zones=blue_zones, blue_unpaired=blue_unpaired,
        count_check=count_check,
        claimed_label_strings=claimed_label_strings,
    )
