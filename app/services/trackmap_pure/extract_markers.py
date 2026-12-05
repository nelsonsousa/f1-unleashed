"""Extract markers."""

from __future__ import annotations

import math

from app.services.trackmap.centerline_extractor import Point, Triangle
from app.services.trackmap.centerline_finalizer import (
    _cut_and_restitch,
    _find_control_line_insertion,
)
from app.services.trackmap.straight_mode_zone_extractor import (
    _cumulative_arc_lengths,
    _project_to_centerline,
)
from app.services.trackmap.track_marker_extractor import (
    MarkerCandidate,
    _build_candidates,
    _cluster_centroid,
    _cluster_vertices,
    _find_collinear_triple,
    _intersect_line_with_centerline,
    _point_to_line_distance,
    _principal_axis_angle_deg,
    _split_by_area_gap,
)

BLACK_FILL_COLOUR = 0.0
_INTERSECTION_AGREEMENT_TOL_PT = 0.5
CONTROL_LINE_MARKER_MAX_DISTANCE_TO_POLE_LINE_PT = 5.0
CONTROL_LINE_MARKER_MAX_DISTANCE_TO_POLE_EDGE_PT = 5.0
_CONTROL_LINE_MARKER_ANGLE_TOL_DEG = 30.0


def _is_black_marker_triangle(obj: dict) -> bool:
    return (
        "text" not in obj
        and bool(obj["fill"])
        and obj["non_stroking_color"] == BLACK_FILL_COLOUR
        and len(obj["pts"]) == 3
    )


def _centerline_points(centerline: dict) -> list[Point]:
    points = [(p["x"], p["y"]) for p in centerline["points"]]
    if not points:
        raise ValueError("extractMarkers: trackObject.centerline has no points")
    return points


def _triangles_of(icon: dict) -> list[Triangle]:
    return [tuple((p["x"], p["y"]) for p in tri) for tri in icon["triangles"]]


def _bbox_midpoint(bbox: dict) -> Point:
    return ((bbox["x0"] + bbox["x1"]) / 2.0, (bbox["y0"] + bbox["y1"]) / 2.0)


def _resolve_pole_line(control_line_tris: list[Triangle], centerline_points: list[Point],
                        flag_position: Point) -> tuple[Point, float, Point, Point]:
    try:
        small, _large, _split_ratio = _split_by_area_gap(control_line_tris)
    except ValueError as exc:
        raise ValueError(
            f"extractMarkers: cannot split controlLineIcon's triangles by area into a "
            f"large/small cluster: {exc}"
        ) from exc

    vertex_clusters = _cluster_vertices([p for t in small for p in t])
    if len(vertex_clusters) < 3:
        raise ValueError(
            f"extractMarkers: only {len(vertex_clusters)} vertex cluster(s) found among "
            f"the pole's small-area triangles -- need at least 3 to test for a collinear "
            f"pole triple"
        )

    triple, _deviation, qualifying, all_triples = _find_collinear_triple(vertex_clusters)
    if triple is None:
        raise ValueError(
            f"extractMarkers: no decisive collinear triple among {len(vertex_clusters)} "
            f"vertex clusters ({len(qualifying)} qualifying of {len(all_triples)} "
            f"candidates) -- cannot resolve the pole's line"
        )

    centroids = [_cluster_centroid(c) for c in vertex_clusters]
    i, j, k = triple
    triple_points = [centroids[i], centroids[j], centroids[k]]
    direction_deg = _principal_axis_angle_deg(triple_points)
    reference_point = (
        sum(p[0] for p in triple_points) / 3,
        sum(p[1] for p in triple_points) / 3,
    )

    intersection, nearest_dist = _intersect_line_with_centerline(
        centerline_points, reference_point, direction_deg, flag_position)
    if intersection is None:
        raise ValueError(
            f"extractMarkers: pole's line (direction {direction_deg:.2f} deg) does not "
            f"intersect the centerline; nearest centerline point is "
            f"{nearest_dist:.2f}pt away"
        )
    edge_point = min(
        triple_points,
        key=lambda p: math.hypot(p[0] - intersection[0], p[1] - intersection[1]),
    )
    return reference_point, direction_deg, edge_point, intersection


def _build_marker_candidate_pool(elements: list[dict], centerline_points: list[Point]
                                  ) -> tuple[list[MarkerCandidate], dict[Triangle, dict]]:
    black_objs = [obj for obj in elements if _is_black_marker_triangle(obj)]
    tri_to_obj: dict[Triangle, dict] = {}
    for obj in black_objs:
        tri = tuple(tuple(p) for p in obj["pts"])
        tri_to_obj[tri] = obj
    tris = list(tri_to_obj.keys())
    candidates = _build_candidates(tris, centerline_points)
    return candidates, tri_to_obj


def _point_to_bbox_distance(point: Point, bbox: tuple[float, float, float, float]) -> float:
    dx = max(bbox[0] - point[0], 0.0, point[0] - bbox[2])
    dy = max(bbox[1] - point[1], 0.0, point[1] - bbox[3])
    return math.hypot(dx, dy)


def _markers_on_pole(pool: list[MarkerCandidate], reference_point: Point,
                      direction_deg: float, edge_point: Point) -> list[MarkerCandidate]:
    excluded = []
    for cand in pool:
        if _point_to_line_distance(cand.centroid, reference_point, direction_deg) \
                >= CONTROL_LINE_MARKER_MAX_DISTANCE_TO_POLE_LINE_PT:
            continue
        angle_diff = abs(cand.long_axis_angle_deg - direction_deg) % 180.0
        angle_diff = min(angle_diff, 180.0 - angle_diff)
        if angle_diff > _CONTROL_LINE_MARKER_ANGLE_TOL_DEG:
            continue
        if _point_to_bbox_distance(edge_point, cand.bbox) >= CONTROL_LINE_MARKER_MAX_DISTANCE_TO_POLE_EDGE_PT:
            continue
        excluded.append(cand)
    return excluded


def _resolve_control_line(track_object: dict, elements: list[dict],
                           centerline_points: list[Point],
                           candidate_pool: list[MarkerCandidate]) -> tuple[Point, str, list[MarkerCandidate]]:
    control_line_icon = track_object.get("controlLineIcon")
    computed_position = track_object.get("controlLinePosition")
    if not control_line_icon or not computed_position:
        raise ValueError(
            "extractMarkers: trackObject.controlLineIcon/controlLinePosition missing -- "
            "extract_icons and extract_direction must run before extract_markers"
        )

    flag_position = _bbox_midpoint(control_line_icon["bbox"])
    reference_point, direction_deg, edge_point, intersection = _resolve_pole_line(
        _triangles_of(control_line_icon), centerline_points, flag_position)

    computed_point = (computed_position["x"], computed_position["y"])
    if math.hypot(intersection[0] - computed_point[0],
                  intersection[1] - computed_point[1]) > _INTERSECTION_AGREEMENT_TOL_PT:
        raise ValueError(
            f"extractMarkers: recomputed pole/centerline intersection {intersection} "
            f"disagrees with trackObject.controlLinePosition {computed_point} by more "
            f"than {_INTERSECTION_AGREEMENT_TOL_PT}pt -- Stage 1 cannot proceed"
        )

    excluded = _markers_on_pole(candidate_pool, reference_point, direction_deg, edge_point)
    return computed_point, "computed", excluded


def _restitch_centerline(centerline_points: list[Point], control_point: Point
                          ) -> tuple[list[Point], list[float], float]:
    seg_index, _t, interp_point = _find_control_line_insertion(centerline_points, control_point)
    restitched = _cut_and_restitch(centerline_points, interp_point, seg_index)
    cum_pdf = _cumulative_arc_lengths(restitched)
    total_length_pdf = cum_pdf[-1] + math.hypot(
        restitched[-1][0] - restitched[0][0], restitched[-1][1] - restitched[0][1])
    return restitched, cum_pdf, total_length_pdf


def _point_at_arc_length(restitched: list[Point], cum_pdf: list[float],
                          total_length_pdf: float, target_arc_pdf: float) -> Point:
    target = target_arc_pdf % total_length_pdf
    n = len(restitched)
    for i in range(n):
        seg_start = cum_pdf[i]
        seg_end = cum_pdf[i + 1] if i + 1 < n else total_length_pdf
        seg_len = seg_end - seg_start
        if target <= seg_end or i == n - 1:
            t = 0.0 if seg_len <= 1e-9 else max(0.0, min(1.0, (target - seg_start) / seg_len))
            a, b = restitched[i], restitched[(i + 1) % n]
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
    return restitched[-1]


def _point_dict(p: Point) -> dict:
    return {"x": p[0], "y": p[1]}


def _pick_closest(pool: list[MarkerCandidate], restitched: list[Point], cum_pdf: list[float],
                   scale: float, target_m: float) -> MarkerCandidate | None:
    if not pool:
        return None
    return min(
        pool,
        key=lambda c: abs(_project_to_centerline(restitched, cum_pdf, c.centroid).arc_length * scale - target_m),
    )


def _assign_sector_marker(pool: list[MarkerCandidate], restitched: list[Point],
                           cum_pdf: list[float], total_length_pdf: float, scale: float,
                           target_m: float) -> tuple[dict, MarkerCandidate | None]:
    winner = _pick_closest(pool, restitched, cum_pdf, scale, target_m)
    if winner is not None:
        arc_m = _project_to_centerline(restitched, cum_pdf, winner.centroid).arc_length * scale
        return {"position": _point_dict(winner.centroid), "source": "detected", "arcLengthM": arc_m}, winner

    point = _point_at_arc_length(restitched, cum_pdf, total_length_pdf, target_m / scale)
    return {"position": _point_dict(point), "source": "computed", "arcLengthM": target_m}, None


_LABEL_MATCH_MAX_DISTANCE_PT = 35.0
_MARKER_LABELS = ("S1", "S2", "T", "SC1", "SC2")


def _detected_marker(cand: MarkerCandidate, restitched: list[Point], cum_pdf: list[float],
                     scale: float) -> dict:
    arc_m = _project_to_centerline(restitched, cum_pdf, cand.centroid).arc_length * scale
    return {"position": _point_dict(cand.centroid), "source": "detected", "arcLengthM": arc_m}


def _match_labels_to_candidates(elements: list[dict], pool: list[MarkerCandidate]
                                ) -> dict[str, MarkerCandidate]:
    labels = [(o["text"].strip().upper(), o) for o in elements
              if "text" in o and o["text"].strip().upper() in _MARKER_LABELS]
    pairs = sorted(
        (_point_to_bbox_distance(c.centroid, tuple(lab["bbox"])), key, id(c), c)
        for key, lab in labels for c in pool
    )
    matched: dict[str, MarkerCandidate] = {}
    used: set[int] = set()
    for dist, key, cid, cand in pairs:
        if dist > _LABEL_MATCH_MAX_DISTANCE_PT:
            break
        if key in matched or cid in used:
            continue
        matched[key] = cand
        used.add(cid)
    return matched


def _resolve_speed_trap(pool: list[MarkerCandidate], restitched: list[Point],
                         cum_pdf: list[float], scale: float) -> tuple[dict | None, list[dict]]:
    if len(pool) == 1:
        winner = pool[0]
        arc_m = _project_to_centerline(restitched, cum_pdf, winner.centroid).arc_length * scale
        return {"position": _point_dict(winner.centroid), "source": "detected", "arcLengthM": arc_m}, []

    if len(pool) == 0:
        return None, []

    ambiguous = [{"bbox": c.bbox, "centroid": _point_dict(c.centroid)} for c in pool]
    return None, ambiguous


def extract_markers(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    centerline = track_object.get("centerline")
    if not centerline:
        raise ValueError("extractMarkers: trackObject.centerline missing -- extract_centerline must run first")
    track_data = track_object.get("trackData")
    if not track_data or "sectorLength" not in track_data:
        raise ValueError("extractMarkers: trackObject.trackData.sectorLength missing -- extract_info_panel must run first")

    centerline_points = _centerline_points(centerline)
    candidate_pool, tri_to_obj = _build_marker_candidate_pool(elements, centerline_points)

    control_point, control_source, control_markers = _resolve_control_line(
        track_object, elements, centerline_points, candidate_pool)

    remaining_pool = [c for c in candidate_pool if not any(c is m for m in control_markers)]

    restitched, cum_pdf, total_length_pdf = _restitch_centerline(centerline_points, control_point)
    trackLength_m = track_data["trackLength"]
    scale = trackLength_m / total_length_pdf

    sector_length = track_data["sectorLength"]
    s1_target_m = sector_length["S1"]["length"]
    s2_target_m = s1_target_m + sector_length["S2"]["length"]

    by_label = _match_labels_to_candidates(elements, remaining_pool)
    labelled_ids = {id(c) for c in by_label.values()}
    arc_pool = [c for c in remaining_pool if id(c) not in labelled_ids]

    def sector(key, target_m):
        nonlocal arc_pool
        if key in by_label:
            cand = by_label[key]
            return _detected_marker(cand, restitched, cum_pdf, scale), cand
        result, cand = _assign_sector_marker(arc_pool, restitched, cum_pdf, total_length_pdf, scale, target_m)
        arc_pool = [c for c in arc_pool if c is not cand]
        return result, cand

    s1_result, s1_marker = sector("S1", s1_target_m)
    s2_result, s2_marker = sector("S2", s2_target_m)

    sc_results = {key: (_detected_marker(by_label[key], restitched, cum_pdf, scale) if key in by_label else None)
                  for key in ("SC1", "SC2")}
    sc_markers = [by_label[key] for key in ("SC1", "SC2") if key in by_label]
    remaining_pool = arc_pool
    if "T" in by_label:
        remaining_pool = [by_label["T"]]

    t_result, t_ambiguous = _resolve_speed_trap(remaining_pool, restitched, cum_pdf, scale)

    s1_arc_m = s1_result["arcLengthM"]
    s2_arc_m = s2_result["arcLengthM"]
    actual_sector2_m = s2_arc_m - s1_arc_m
    actual_sector3_m = trackLength_m - s2_arc_m
    expected_sector2_m = sector_length["S2"]["length"]
    expected_sector3_m = sector_length["S3"]["length"]

    track_markers = {
        "controlLine": {"position": _point_dict(control_point), "source": control_source},
        "S1": s1_result,
        "S2": s2_result,
        "T": t_result,
        **sc_results,
    }
    cross_check = {
        "sector2": {
            "expectedM": expected_sector2_m,
            "actualM": actual_sector2_m,
            "discrepancyM": actual_sector2_m - expected_sector2_m,
        },
        "sector3": {
            "expectedM": expected_sector3_m,
            "actualM": actual_sector3_m,
            "discrepancyM": actual_sector3_m - expected_sector3_m,
        },
    }

    new_track_object = {
        **track_object,
        "trackMarkers": track_markers,
        "trackMarkerCrossCheck": cross_check,
    }
    ambiguity: dict = {}
    if len(control_markers) >= 2:
        ambiguity["controlLine"] = [
            {"bbox": c.bbox, "centroid": _point_dict(c.centroid)} for c in control_markers]
    if t_ambiguous:
        ambiguity["T"] = t_ambiguous
    if ambiguity:
        new_track_object["trackMarkerAmbiguity"] = ambiguity

    claimed_tris: set[Triangle] = set()
    for marker in (*control_markers, s1_marker, s2_marker, *sc_markers):
        if marker is not None:
            claimed_tris.update(marker.tris)
    if t_result is not None and not t_ambiguous and remaining_pool:
        claimed_tris.update(remaining_pool[0].tris)

    removed_ids = {id(tri_to_obj[t]) for t in claimed_tris if t in tri_to_obj}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
