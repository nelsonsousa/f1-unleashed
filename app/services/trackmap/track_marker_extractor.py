"""Track marker extractor."""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field

from app.services.trackmap.centerline_extractor import Point, Triangle, extract_black_triangle_family
from app.services.trackmap.centerline_extractor_v4 import extract_v4_from_black_triangles
from app.services.trackmap.checkered_flag_matcher import (
    CONTROL_LINE_LABEL,
    CheckeredFlagNotFoundError,
    _colours_match,
    _legend_exclusion_bbox,
    find_legend_icon_match,
)
from app.services.trackmap.page_object_extractor import find_circuit_data_panel_bbox, find_legend

BBox = tuple[float, float, float, float]

MIN_ELONGATION_RATIO = 2.0
PERPENDICULARITY_TOL_DEG = 30.0
COLOUR_MATCH_TOL = 0.02
MARKER_BBOX_OVERLAP_TOL = 0.1
VERTEX_DEDUP_TOL = 1e-6

MARKER_CENTERLINE_PROXIMITY_TOL_PT = 5.0

MIN_GROUP_FILL_RATIO = 0.7

POLE_VERTEX_CLUSTER_RADIUS_PT = 1.0

POLE_COLLINEAR_TOLERANCE_PT = 0.5

CORROBORATION_MAX_DISTANCE_PT = 50.0
CORROBORATION_ANGLE_TOL_DEG = 30.0

BLACK_LABEL_TEXTS = ("S1", "S2", "T")
BLACK_ROLE_LABELS = ("S1", "S2", "T")
GREEN_ROLE_LABELS = ("OT-D", "OT-A")


def _bbox_of_tris(tris: list[Triangle]) -> BBox:
    xs = [p[0] for t in tris for p in t]
    ys = [p[1] for t in tris for p in t]
    return (min(xs), min(ys), max(xs), max(ys))


def _bboxes_overlap(a: BBox, b: BBox, tol: float = MARKER_BBOX_OVERLAP_TOL) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return ax0 - tol <= bx1 and ax1 + tol >= bx0 and ay0 - tol <= by1 and ay1 + tol >= by0


def _group_by_bbox_overlap(tris: list[Triangle]) -> list[list[Triangle]]:
    boxes = [_bbox_of_tris([t]) for t in tris]
    n = len(boxes)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            if _bboxes_overlap(boxes[i], boxes[j]):
                union(i, j)

    clusters: dict[int, list[int]] = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)
    return [[tris[i] for i in group] for group in clusters.values()]


@dataclass
class RectGeometry:
    long_side: float
    short_side: float
    ratio: float
    long_axis_angle_deg: float


def _dedup_points(pts: list[Point], tol: float = VERTEX_DEDUP_TOL) -> list[Point]:
    uniq: list[Point] = []
    for p in pts:
        if not any(math.hypot(p[0] - q[0], p[1] - q[1]) < tol for q in uniq):
            uniq.append(p)
    return uniq


def _convex_hull(points: list[Point]) -> list[Point]:
    pts = sorted(set(points))
    if len(pts) <= 2:
        return pts

    def cross(o: Point, a: Point, b: Point) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[Point] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)

    upper: list[Point] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)

    return lower[:-1] + upper[:-1]


def _min_area_rect_geometry(pts: list[Point]) -> RectGeometry | None:
    hull = _convex_hull(pts)
    if len(hull) < 3:
        return None

    n = len(hull)
    best: tuple[float, float, float, float, float] | None = None
    for i in range(n):
        ax, ay = hull[i]
        bx, by = hull[(i + 1) % n]
        edge_len = math.hypot(bx - ax, by - ay)
        if edge_len < 1e-9:
            continue
        ux, uy = (bx - ax) / edge_len, (by - ay) / edge_len
        vx, vy = -uy, ux
        proj_u = [(p[0] - ax) * ux + (p[1] - ay) * uy for p in hull]
        proj_v = [(p[0] - ax) * vx + (p[1] - ay) * vy for p in hull]
        width = max(proj_u) - min(proj_u)
        height = max(proj_v) - min(proj_v)
        area = width * height
        if best is None or area < best[0]:
            best = (area, width, height, ux, uy)

    if best is None:
        return None

    _, width, height, ux, uy = best
    if min(width, height) <= 0.0:
        return None

    angle_u = math.degrees(math.atan2(uy, ux)) % 180.0
    angle_v = math.degrees(math.atan2(ux, -uy)) % 180.0
    long_side, short_side, angle = (
        (width, height, angle_u) if width >= height else (height, width, angle_v)
    )

    return RectGeometry(
        long_side=long_side,
        short_side=short_side,
        ratio=long_side / short_side,
        long_axis_angle_deg=angle,
    )


def _group_centroid(pts: list[Point]) -> Point:
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _nearest_centerline_tangent_deg(centerline: list[Point], point: Point) -> tuple[float, float]:
    dists = [math.hypot(point[0] - p[0], point[1] - p[1]) for p in centerline]
    idx = min(range(len(centerline)), key=lambda i: dists[i])
    n = len(centerline)
    p_prev = centerline[(idx - 1) % n]
    p_next = centerline[(idx + 1) % n]
    tangent = math.degrees(math.atan2(p_next[1] - p_prev[1], p_next[0] - p_prev[0])) % 180.0
    return dists[idx], tangent


def _perpendicular_deviation_deg(axis_angle: float, tangent_angle: float) -> float:
    diff = abs(axis_angle - tangent_angle) % 180.0
    diff = min(diff, 180.0 - diff)
    return abs(diff - 90.0)


@dataclass
class MarkerCandidate:
    tris: list[Triangle] = field(repr=False)
    bbox: BBox
    centroid: Point
    long_side: float
    short_side: float
    ratio: float
    long_axis_angle_deg: float
    nearest_centerline_distance: float
    perpendicular_deviation_deg: float
    nearest_label_text: str | None
    nearest_label_distance: float | None
    identified_role: str | None
    candidate_roles: list[str] = field(default_factory=list)


@dataclass
class ControlLinePosition:
    performed: bool
    resolved: bool
    reason: str
    checkered_flag_bbox: BBox | None = None
    large_cluster_bbox: BBox | None = None
    area_split_ratio: float | None = None
    large_cluster_size: int | None = None
    small_cluster_size: int | None = None
    vertex_cluster_count: int | None = None
    vertex_cluster_sizes: list[int] | None = None
    vertex_cluster_centroids: list[Point] | None = None
    pole_coherent: bool | None = None
    pole_triple_indices: tuple[int, int, int] | None = None
    pole_triple_deviation: float | None = None
    pole_candidate_triples: list[tuple[tuple[int, int, int], float]] | None = None
    has_pole: bool | None = None
    pole_reference_point: Point | None = None
    pole_direction_deg: float | None = None
    resolved_position: Point | None = None
    nearest_centerline_distance_if_unresolved: float | None = None
    corroboration_checked: bool = False
    corroborating_black_marker: MarkerCandidate | None = None


@dataclass
class TrackMarkerResult:
    slug: str
    black_candidates: list[MarkerCandidate]
    black_roles_found: dict[str, MarkerCandidate]
    black_roles_missing: list[str]
    black_unidentified: list[MarkerCandidate]
    control_line_position: ControlLinePosition
    green_colour_resolved: bool
    green_colour: object
    green_colour_source: str | None
    green_colour_notes: list[str]
    green_candidates: list[MarkerCandidate]
    green_roles_found: dict[str, list[MarkerCandidate]]
    green_roles_missing: list[str]
    green_role_notes: list[str]
    claimed_label_strings: list[dict] = field(default_factory=list)


def _outside_bbox(bbox: BBox, exclude: BBox | None) -> bool:
    if exclude is None:
        return True
    bx0, by0, bx1, by1 = exclude
    x0, y0, x1, y1 = bbox
    return x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1


def _collect_marker_triangle_pool(curves: list[dict], colour, colour_tol: float,
                                   legend_bbox: BBox | None, track_tris: set[Triangle],
                                   claimed: set[Triangle] | None,
                                   panel_bbox: BBox | None = None) -> list[Triangle]:
    pool = []
    for c in curves:
        if len(c["pts"]) != 3:
            continue
        tri_colour = c["non_stroking_color"] if c["fill"] else (
            c["stroking_color"] if c["stroke"] else None)
        if not _colours_match(tri_colour, colour, colour_tol):
            continue
        if not _outside_bbox(c["bbox"], legend_bbox):
            continue
        if not _outside_bbox(c["bbox"], panel_bbox):
            continue
        tri = tuple(tuple(p) for p in c["pts"])
        if tri in track_tris:
            continue
        if claimed is not None and tri in claimed:
            continue
        pool.append(tri)
    return pool


def _build_candidates(tris: list[Triangle], centerline: list[Point]) -> list[MarkerCandidate]:
    candidates: list[MarkerCandidate] = []
    if not centerline:
        return candidates

    for group in _group_by_bbox_overlap(tris):
        if len(group) < 2:
            continue
        pts = _dedup_points([p for t in group for p in t])
        if len(pts) < 3:
            continue

        centroid = _group_centroid(pts)
        dist, tangent = _nearest_centerline_tangent_deg(centerline, centroid)
        if dist > MARKER_CENTERLINE_PROXIMITY_TOL_PT:
            continue

        geom = _min_area_rect_geometry(pts)
        if geom is None or geom.ratio < MIN_ELONGATION_RATIO:
            continue

        rect_area = geom.long_side * geom.short_side
        tri_area_sum = sum(_triangle_area(t) for t in group)
        fill_ratio = tri_area_sum / rect_area if rect_area > 0.0 else 0.0
        if fill_ratio < MIN_GROUP_FILL_RATIO:
            continue

        deviation = _perpendicular_deviation_deg(geom.long_axis_angle_deg, tangent)
        if deviation > PERPENDICULARITY_TOL_DEG:
            continue

        candidates.append(MarkerCandidate(
            tris=group,
            bbox=_bbox_of_tris(group),
            centroid=centroid,
            long_side=geom.long_side,
            short_side=geom.short_side,
            ratio=geom.ratio,
            long_axis_angle_deg=geom.long_axis_angle_deg,
            nearest_centerline_distance=dist,
            perpendicular_deviation_deg=deviation,
            nearest_label_text=None,
            nearest_label_distance=None,
            identified_role=None,
        ))
    return candidates


def _label_centroid(s: dict) -> Point:
    x0, y0, x1, y1 = s["bbox"]
    return ((x0 + x1) / 2, (y0 + y1) / 2)


def _identify_black_candidates(candidates: list[MarkerCandidate], strings: list[dict],
                                legend_bbox: BBox | None, panel_bbox: BBox | None = None
                                ) -> tuple[dict[str, MarkerCandidate], list[str],
                                           list[MarkerCandidate], list[dict]]:
    labels = [s for s in strings if s["text"].strip().upper() in BLACK_LABEL_TEXTS
              and _outside_bbox(s["bbox"], legend_bbox)
              and _outside_bbox(s["bbox"], panel_bbox)]

    for cand in candidates:
        best_label, best_dist = None, None
        for lbl in labels:
            d = math.hypot(cand.centroid[0] - _label_centroid(lbl)[0],
                            cand.centroid[1] - _label_centroid(lbl)[1])
            if best_dist is None or d < best_dist:
                best_label, best_dist = lbl["text"].strip().upper(), d
        cand.nearest_label_text = best_label
        cand.nearest_label_distance = best_dist

    triples = []
    for i, cand in enumerate(candidates):
        for lbl in labels:
            d = math.hypot(cand.centroid[0] - _label_centroid(lbl)[0],
                            cand.centroid[1] - _label_centroid(lbl)[1])
            triples.append((d, i, lbl["text"].strip().upper()))
    triples.sort(key=lambda t: t[0])

    assigned_candidate_idx: set[int] = set()
    assigned_label: set[str] = set()
    roles_found: dict[str, MarkerCandidate] = {}
    for _, i, label_text in triples:
        if i in assigned_candidate_idx or label_text in assigned_label:
            continue
        assigned_candidate_idx.add(i)
        assigned_label.add(label_text)
        candidates[i].identified_role = label_text
        roles_found[label_text] = candidates[i]

    unidentified = [c for i, c in enumerate(candidates) if i not in assigned_candidate_idx]

    missing = [role for role in BLACK_ROLE_LABELS if role not in roles_found]

    if unidentified and len(unidentified) == len(missing):
        for cand in unidentified:
            cand.candidate_roles = list(missing)

    return roles_found, missing, unidentified, labels


def _principal_axis_angle_deg(pts: list[Point]) -> float:
    n = len(pts)
    cx = sum(p[0] for p in pts) / n
    cy = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - cx) ** 2 for p in pts)
    syy = sum((p[1] - cy) ** 2 for p in pts)
    sxy = sum((p[0] - cx) * (p[1] - cy) for p in pts)
    return math.degrees(0.5 * math.atan2(2 * sxy, sxx - syy)) % 180.0


def _triangle_area(tri: Triangle) -> float:
    (x1, y1), (x2, y2), (x3, y3) = tri
    return abs((x2 - x1) * (y3 - y1) - (x3 - x1) * (y2 - y1)) / 2.0


def _largest_ratio_gap_split(values: list[float]) -> tuple[list[int], list[int], float]:
    if len(values) < 2:
        raise ValueError(f"cannot split {len(values)} value(s) -- need at least 2 to find a "
                          f"split point")

    order = sorted(range(len(values)), key=lambda i: values[i])
    best_idx, best_ratio = None, 0.0
    for i in range(1, len(order)):
        v_prev, v_curr = values[order[i - 1]], values[order[i]]
        if v_prev <= 1e-9:
            ratio = float("inf") if v_curr > 1e-9 else 1.0
        else:
            ratio = v_curr / v_prev
        if ratio > best_ratio:
            best_ratio, best_idx = ratio, i

    small = order[:best_idx]
    large = order[best_idx:]
    return small, large, best_ratio


def _split_by_area_gap(tris: list[Triangle]) -> tuple[list[Triangle], list[Triangle], float]:
    if len(tris) < 2:
        raise ValueError(f"cannot split {len(tris)} triangle(s) into area clusters -- need "
                          f"at least 2 to find a split point")

    areas = [_triangle_area(t) for t in tris]
    small_idx, large_idx, ratio = _largest_ratio_gap_split(areas)
    small = [tris[i] for i in small_idx]
    large = [tris[i] for i in large_idx]
    return small, large, ratio


def _cluster_vertices(points: list[Point], radius: float = POLE_VERTEX_CLUSTER_RADIUS_PT
                       ) -> list[list[Point]]:
    n = len(points)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            if math.hypot(points[i][0] - points[j][0], points[i][1] - points[j][1]) <= radius:
                union(i, j)

    clusters: dict[int, list[int]] = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)
    return [[points[i] for i in idxs] for idxs in clusters.values()]


def _cluster_centroid(cluster: list[Point]) -> Point:
    return (sum(p[0] for p in cluster) / len(cluster), sum(p[1] for p in cluster) / len(cluster))


def _collinearity_deviation(a: Point, b: Point, c: Point) -> float:
    area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1]))
    longest = max(math.hypot(a[0] - b[0], a[1] - b[1]),
                  math.hypot(b[0] - c[0], b[1] - c[1]),
                  math.hypot(a[0] - c[0], a[1] - c[1]))
    return area2 / longest if longest > 1e-9 else 0.0


def _find_collinear_triple(clusters: list[list[Point]]
                            ) -> tuple[tuple[int, int, int] | None, float | None,
                                       list[tuple[tuple[int, int, int], float]],
                                       list[tuple[tuple[int, int, int], float]]]:
    centroids = [_cluster_centroid(c) for c in clusters]
    triples: list[tuple[tuple[int, int, int], float]] = []
    for i, j, k in itertools.combinations(range(len(centroids)), 3):
        dev = _collinearity_deviation(centroids[i], centroids[j], centroids[k])
        triples.append(((i, j, k), dev))
    triples.sort(key=lambda t: t[1])

    qualifying = [t for t in triples if t[1] <= POLE_COLLINEAR_TOLERANCE_PT]

    if len(qualifying) == 1:
        winner_triple, winner_dev = qualifying[0]
        return winner_triple, winner_dev, qualifying, triples

    return None, None, qualifying, triples


def _point_to_line_distance(point: Point, line_point: Point, direction_deg: float) -> float:
    rad = math.radians(direction_deg)
    dx, dy = math.cos(rad), math.sin(rad)
    px, py = point[0] - line_point[0], point[1] - line_point[1]
    return abs(px * dy - py * dx)


def _segment_line_intersection(line_point: Point, direction_deg: float,
                                seg_a: Point, seg_b: Point) -> Point | None:
    rad = math.radians(direction_deg)
    dx, dy = math.cos(rad), math.sin(rad)
    ax, ay = seg_a
    ex, ey = seg_b[0] - ax, seg_b[1] - ay
    det = dx * ey - dy * ex
    if abs(det) < 1e-9:
        return None
    px, py = line_point
    s = (dy * (ax - px) - dx * (ay - py)) / det
    if not (0.0 <= s <= 1.0):
        return None
    return (ax + s * ex, ay + s * ey)


def _intersect_line_with_centerline(centerline: list[Point], line_point: Point,
                                     direction_deg: float, prefer_near: Point
                                     ) -> tuple[Point | None, float | None]:
    n = len(centerline)
    hits: list[Point] = []
    for i in range(n):
        hit = _segment_line_intersection(line_point, direction_deg, centerline[i],
                                          centerline[(i + 1) % n])
        if hit is not None:
            hits.append(hit)

    if hits:
        best = min(hits, key=lambda h: math.hypot(h[0] - prefer_near[0], h[1] - prefer_near[1]))
        return best, None

    nearest_dist = min(_point_to_line_distance(p, line_point, direction_deg) for p in centerline)
    return None, nearest_dist


def _resolve_control_line_via_pole(strings: list[dict], curves: list[dict], slug: str,
                                    centerline: list[Point]) -> ControlLinePosition:
    try:
        _icon, winner = find_legend_icon_match(strings, curves, slug, CONTROL_LINE_LABEL)
    except CheckeredFlagNotFoundError as exc:
        return ControlLinePosition(
            performed=False, resolved=False,
            reason=f"checkered-flag icon match unavailable, cannot determine control-line "
                   f"position: {exc}")

    flag_position = ((winner.bbox[0] + winner.bbox[2]) / 2, (winner.bbox[1] + winner.bbox[3]) / 2)

    try:
        small, large, split_ratio = _split_by_area_gap(winner.tris)
    except ValueError as exc:
        return ControlLinePosition(
            performed=True, resolved=False,
            reason=f"cannot split checkered-flag match's {len(winner.tris)} triangle(s) by "
                   f"area into a large/small cluster: {exc}",
            checkered_flag_bbox=winner.bbox)

    large_bbox = _bbox_of_tris(large)

    small_vertex_instances = [p for t in small for p in t]
    vertex_clusters = _cluster_vertices(small_vertex_instances)

    diag_after_split = dict(
        checkered_flag_bbox=winner.bbox, large_cluster_bbox=large_bbox,
        area_split_ratio=split_ratio, large_cluster_size=len(large),
        small_cluster_size=len(small), vertex_cluster_count=len(vertex_clusters),
        vertex_cluster_sizes=[len(c) for c in vertex_clusters])

    if len(vertex_clusters) < 3:
        return ControlLinePosition(
            performed=True, resolved=False,
            reason=f"only {len(vertex_clusters)} vertex cluster(s) found among the "
                   f"{len(small)} small-area triangles' vertices (radius "
                   f"{POLE_VERTEX_CLUSTER_RADIUS_PT}pt) -- need at least 3 to test for a "
                   f"collinear pole triple.",
            has_pole=False, **diag_after_split)

    triple, deviation, qualifying_triples, all_triples = _find_collinear_triple(vertex_clusters)

    diag_with_centroids = dict(diag_after_split,
                                vertex_cluster_centroids=[_cluster_centroid(c) for c in vertex_clusters])

    if triple is None:
        if len(qualifying_triples) == 0:
            best_triple, best_dev = all_triples[0]
            reason = (f"no triple of the {len(vertex_clusters)} vertex clusters is collinear "
                      f"within {POLE_COLLINEAR_TOLERANCE_PT}pt -- best candidate is triple "
                      f"{best_triple} at deviation {best_dev:.4f}pt ({len(all_triples)} "
                      f"candidate triple(s) tested in total); refusing to force it.")
        else:
            reason = (f"{len(qualifying_triples)} triples of the {len(vertex_clusters)} "
                      f"vertex clusters are each collinear within "
                      f"{POLE_COLLINEAR_TOLERANCE_PT}pt -- genuinely ambiguous; not resolving "
                      f"by picking the lowest deviation. Qualifying triples (indices, "
                      f"deviation): "
                      f"{[(t, round(dev, 4)) for t, dev in qualifying_triples]}")
        return ControlLinePosition(
            performed=True, resolved=False,
            reason=reason,
            pole_coherent=False, has_pole=False, pole_candidate_triples=all_triples,
            **diag_with_centroids)

    cluster_centroids = [_cluster_centroid(c) for c in vertex_clusters]
    i, j, k = triple
    triple_points = [cluster_centroids[i], cluster_centroids[j], cluster_centroids[k]]
    direction_deg = _principal_axis_angle_deg(triple_points)
    reference_point = (sum(p[0] for p in triple_points) / 3, sum(p[1] for p in triple_points) / 3)

    common_kwargs = dict(diag_with_centroids, pole_coherent=True,
                          pole_triple_indices=triple, pole_triple_deviation=deviation,
                          has_pole=True, pole_reference_point=reference_point,
                          pole_direction_deg=direction_deg)

    if not centerline:
        return ControlLinePosition(
            performed=True, resolved=False,
            reason="pole identified (direction %.2f deg, reference point %s) but the track "
                   "centerline is empty -- cannot test for an intersection."
                   % (direction_deg, reference_point),
            **common_kwargs)

    intersection, nearest_dist = _intersect_line_with_centerline(
        centerline, reference_point, direction_deg, flag_position)

    if intersection is None:
        return ControlLinePosition(
            performed=True, resolved=False,
            reason=f"pole identified (direction {direction_deg:.2f} deg, reference point "
                   f"{reference_point}) but its line does not intersect any centerline "
                   f"segment; nearest centerline point is {nearest_dist:.2f}pt from the "
                   f"pole's line -- reporting unresolved rather than forcing a nearest-point "
                   f"substitute.",
            nearest_centerline_distance_if_unresolved=nearest_dist, **common_kwargs)

    return ControlLinePosition(
        performed=True, resolved=True,
        reason=f"pole identified (direction {direction_deg:.2f} deg, reference point "
               f"{reference_point}); its line intersects the centerline at {intersection}.",
        resolved_position=intersection, **common_kwargs)


def _find_corroborating_black_marker(leftover: list[MarkerCandidate], reference_point: Point,
                                      direction_deg: float) -> MarkerCandidate | None:
    best: tuple[float, MarkerCandidate] | None = None
    for cand in leftover:
        dist = _point_to_line_distance(cand.centroid, reference_point, direction_deg)
        if dist > CORROBORATION_MAX_DISTANCE_PT:
            continue
        angle_diff = abs(cand.long_axis_angle_deg - direction_deg) % 180.0
        angle_diff = min(angle_diff, 180.0 - angle_diff)
        if angle_diff > CORROBORATION_ANGLE_TOL_DEG:
            continue
        if best is None or dist < best[0]:
            best = (dist, cand)
    return best[1] if best else None


def _resolve_green_colour(strings: list[dict], curves: list[dict]
                           ) -> tuple[object | None, str | None, list[str]]:
    anchor, legend_strings, _legend_curves = find_legend(strings, curves)
    if anchor is None:
        return None, None, ["legend not found on page"]

    found: dict[str, object] = {}
    for label_text in ("OT D", "OT A"):
        lbl = next((s for s in legend_strings if s["text"].strip().upper() == label_text
                    and s.get("color") is not None), None)
        if lbl is not None:
            found[label_text] = lbl["color"]

    if not found:
        return None, None, ["neither 'OT D' nor 'OT A' legend text string (with a colour) "
                             "was found"]

    if len(found) == 2 and not _colours_match(found["OT D"], found["OT A"]):
        return None, None, [
            f"'OT D' and 'OT A' legend text colours disagree (OT D={found['OT D']!r}, "
            f"OT A={found['OT A']!r}) -- refusing to silently pick one, reporting unresolved"]

    source = " & ".join(found.keys()) if len(found) == 2 else next(iter(found))
    colour = next(iter(found.values()))
    return colour, source, [f"resolved from legend text {source!r}"]


def _compact_text(text: str) -> str:
    return re.sub(r"\s+", "", text).upper()


def _colour_matched_text_pool(strings: list[dict], legend_bbox: BBox | None,
                               green_colour: object,
                               panel_bbox: BBox | None = None) -> list[dict]:
    return [s for s in strings
            if _outside_bbox(s["bbox"], legend_bbox)
            and _outside_bbox(s["bbox"], panel_bbox)
            and s.get("color") is not None
            and _colours_match(s["color"], green_colour, COLOUR_MATCH_TOL)]


def _colour_matched_char_pool(strings: list[dict], legend_bbox: BBox | None,
                               green_colour: object, panel_bbox: BBox | None = None
                               ) -> list[dict]:
    pool = []
    for s in _colour_matched_text_pool(strings, legend_bbox, green_colour, panel_bbox):
        for ch in s.get("chars", []):
            pool.append({"text": ch["text"], "bbox": ch["bbox"], "parent": s})
    return pool


def _ot_family_confirmed_chars(pool: list[dict]) -> bool:
    letters = {c["text"].strip().upper() for c in pool if c["text"].strip()}
    return "O" in letters and "T" in letters


def _ot_role_candidate_chars(pool: list[dict], letter: str) -> list[dict]:
    return [c for c in pool if c["text"].strip().upper() == letter]


def _assign_closest_marker(labels: list[dict], candidates: list[MarkerCandidate], role: str
                            ) -> tuple[MarkerCandidate | None, list[str]]:
    if not labels:
        return None, []
    if not candidates:
        return None, [f"{role}: {len(labels)} colour-matched 'D'/'A' label(s) found "
                       f"({[lbl['text'] for lbl in labels]}) but no green marker candidates "
                       f"exist to assign to it"]

    assignments: list[tuple[dict, int, float]] = []
    for lbl in labels:
        best_i, best_d = None, None
        for i, cand in enumerate(candidates):
            d = math.hypot(cand.centroid[0] - _label_centroid(lbl)[0],
                            cand.centroid[1] - _label_centroid(lbl)[1])
            if best_d is None or d < best_d:
                best_i, best_d = i, d
        assignments.append((lbl, best_i, best_d))

    if len(labels) > 1:
        note = (f"{role}: {len(labels)} colour-matched labels found (expected exactly 1), "
                f"each with its own closest-marker assignment -- genuinely ambiguous, not "
                f"resolving: "
                f"{[(lbl['text'], candidates[i].centroid, round(d, 4)) for lbl, i, d in assignments]}")
        return None, [note]

    _lbl, idx, _dist = assignments[0]
    return candidates[idx], []


def _identify_green_candidates(candidates: list[MarkerCandidate], strings: list[dict],
                                legend_bbox: BBox | None, green_colour: object,
                                panel_bbox: BBox | None = None
                                ) -> tuple[dict[str, list[MarkerCandidate]], list[str], list[str],
                                           list[dict]]:
    pool = _colour_matched_char_pool(strings, legend_bbox, green_colour, panel_bbox)
    if _ot_family_confirmed_chars(pool):
        d_labels = _ot_role_candidate_chars(pool, "D")
        a_labels = _ot_role_candidate_chars(pool, "A")
    else:
        d_labels, a_labels = [], []
    claimed_label_strings = list({id(c["parent"]): c["parent"] for c in d_labels + a_labels}.values())

    for cand in candidates:
        best: tuple[float, dict] | None = None
        for lbl in d_labels + a_labels:
            d = math.hypot(cand.centroid[0] - _label_centroid(lbl)[0],
                            cand.centroid[1] - _label_centroid(lbl)[1])
            if best is None or d < best[0]:
                best = (d, lbl)
        cand.nearest_label_text = best[1]["text"].strip() if best else None
        cand.nearest_label_distance = best[0] if best else None

    d_cand, notes = _assign_closest_marker(d_labels, candidates, "OT-D")
    a_notes: list[str]
    a_cand, a_notes = _assign_closest_marker(a_labels, candidates, "OT-A")
    notes = notes + a_notes

    roles_found: dict[str, list[MarkerCandidate]] = {}
    if d_cand is not None and a_cand is not None and d_cand is a_cand:
        notes.append(f"OT-D and OT-A both resolve to the same closest candidate at "
                     f"{d_cand.centroid} -- genuine ambiguity (a candidate closest to "
                     f"labels of both roles); not resolving either role")
    else:
        if d_cand is not None:
            d_cand.identified_role = "OT-D"
            roles_found["OT-D"] = [d_cand]
        if a_cand is not None:
            a_cand.identified_role = "OT-A"
            roles_found["OT-A"] = [a_cand]

    missing = [role for role in GREEN_ROLE_LABELS if role not in roles_found]
    return roles_found, missing, notes, claimed_label_strings


def extract_track_markers(strings: list[dict], curves: list[dict], slug: str,
                           claimed: set[Triangle] | None = None) -> TrackMarkerResult:
    legend_bbox = _legend_exclusion_bbox(strings, curves)
    panel_bbox = find_circuit_data_panel_bbox(strings)

    black_all = extract_black_triangle_family(curves)
    v4 = extract_v4_from_black_triangles(black_all, slug)
    track_tris = set(v4.even_triangles + v4.odd_triangles)
    centerline = v4.even_centerline or v4.odd_centerline

    black_pool = _collect_marker_triangle_pool(
        curves, 0.0, COLOUR_MATCH_TOL, legend_bbox, track_tris, claimed, panel_bbox)
    black_candidates = _build_candidates(black_pool, centerline)
    black_roles_found, black_roles_missing, black_unidentified, black_claimed_labels = \
        _identify_black_candidates(black_candidates, strings, legend_bbox, panel_bbox)

    control_line_position = _resolve_control_line_via_pole(strings, curves, slug, centerline)
    if control_line_position.resolved:
        control_line_position.corroboration_checked = True
        control_line_position.corroborating_black_marker = _find_corroborating_black_marker(
            black_unidentified, control_line_position.pole_reference_point,
            control_line_position.pole_direction_deg)

    green_colour, green_colour_source, green_colour_notes = _resolve_green_colour(strings, curves)
    if green_colour is None:
        green_candidates: list[MarkerCandidate] = []
        green_roles_found: dict[str, list[MarkerCandidate]] = {}
        green_roles_missing = list(GREEN_ROLE_LABELS)
        green_role_notes: list[str] = []
        green_colour_resolved = False
        green_claimed_labels: list[dict] = []
    else:
        green_pool = _collect_marker_triangle_pool(
            curves, green_colour, COLOUR_MATCH_TOL, legend_bbox, track_tris, claimed, panel_bbox)
        green_candidates = _build_candidates(green_pool, centerline)
        green_roles_found, green_roles_missing, green_role_notes, green_claimed_labels = \
            _identify_green_candidates(green_candidates, strings, legend_bbox, green_colour,
                                        panel_bbox)
        green_colour_resolved = True

    return TrackMarkerResult(
        slug=slug,
        black_candidates=black_candidates,
        black_roles_found=black_roles_found,
        black_roles_missing=black_roles_missing,
        black_unidentified=black_unidentified,
        control_line_position=control_line_position,
        green_colour_resolved=green_colour_resolved,
        green_colour=green_colour,
        green_colour_source=green_colour_source,
        green_colour_notes=green_colour_notes,
        green_candidates=green_candidates,
        green_roles_found=green_roles_found,
        green_roles_missing=green_roles_missing,
        green_role_notes=green_role_notes,
        claimed_label_strings=black_claimed_labels + green_claimed_labels,
    )
