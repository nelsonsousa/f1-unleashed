"""Extract direction."""

from __future__ import annotations

import math

from app.services.trackmap.centerline_extractor import Point, Triangle, _altitude_and_foot
from app.services.trackmap.direction_of_travel import _find_odd_one_out
from app.services.trackmap.track_marker_extractor import (
    _cluster_centroid,
    _cluster_vertices,
    _find_collinear_triple,
    _intersect_line_with_centerline,
    _principal_axis_angle_deg,
    _split_by_area_gap,
    _triangle_area,
)

_TANGENT_SPAN = 3


def _triangles_of(icon: dict) -> list[Triangle]:
    return [tuple((p["x"], p["y"]) for p in tri) for tri in icon["triangles"]]


def _bbox_midpoint(bbox: dict) -> Point:
    return ((bbox["x0"] + bbox["x1"]) / 2.0, (bbox["y0"] + bbox["y1"]) / 2.0)


def _compute_heading_deg(tris: list[Triangle]) -> float:
    if len(tris) != 3:
        raise ValueError(
            f"extractDirection: startLineIcon has {len(tris)} triangles, not the 3 the "
            f"direction-of-travel algorithm requires"
        )

    areas = (_triangle_area(tris[0]), _triangle_area(tris[1]), _triangle_area(tris[2]))
    odd_idx = _find_odd_one_out(areas)
    odd_triangle = tris[odd_idx]

    altitudes = tuple(_altitude_and_foot(odd_triangle, apex_idx=i)[0] for i in range(3))
    smallest_apex_idx = min(range(3), key=lambda i: altitudes[i])
    _length, foot_point = _altitude_and_foot(odd_triangle, apex_idx=smallest_apex_idx)
    vertex_point = odd_triangle[smallest_apex_idx]

    return math.degrees(math.atan2(vertex_point[1] - foot_point[1],
                                    vertex_point[0] - foot_point[0])) % 360.0


def _centerline_points(centerline: dict) -> list[Point]:
    points = [(p["x"], p["y"]) for p in centerline["points"]]
    if not points:
        raise ValueError("extractDirection: trackObject.centerline has no points")
    return points


def orient_to_travel(points: list[Point], control_point: Point, heading_deg: float
                      ) -> list[Point]:
    n = len(points)
    i = min(range(n), key=lambda k: math.hypot(points[k][0] - control_point[0],
                                                 points[k][1] - control_point[1]))
    a, b = points[(i - _TANGENT_SPAN) % n], points[(i + _TANGENT_SPAN) % n]
    heading = math.radians(heading_deg)
    along = (b[0] - a[0]) * math.cos(heading) + (b[1] - a[1]) * math.sin(heading)
    return points[::-1] if along < 0 else points


def _resolve_control_line_point(tris: list[Triangle], centerline_points: list[Point],
                                 flag_position: Point) -> Point:
    try:
        small, _large, _split_ratio = _split_by_area_gap(tris)
    except ValueError as exc:
        raise ValueError(
            f"extractDirection: cannot split controlLineIcon's {len(tris)} triangle(s) by "
            f"area into a large/small cluster: {exc}"
        ) from exc

    small_vertex_instances = [p for t in small for p in t]
    vertex_clusters = _cluster_vertices(small_vertex_instances)
    if len(vertex_clusters) < 3:
        raise ValueError(
            f"extractDirection: only {len(vertex_clusters)} vertex cluster(s) found among "
            f"the {len(small)} small-area triangles' vertices -- need at least 3 to test "
            f"for a collinear pole triple"
        )

    triple, _deviation, qualifying_triples, all_triples = _find_collinear_triple(vertex_clusters)
    if triple is None:
        raise ValueError(
            f"extractDirection: no decisive collinear triple among {len(vertex_clusters)} "
            f"vertex clusters ({len(qualifying_triples)} qualifying of "
            f"{len(all_triples)} candidate triples) -- cannot resolve the pole's line"
        )

    cluster_centroids = [_cluster_centroid(c) for c in vertex_clusters]
    i, j, k = triple
    triple_points = [cluster_centroids[i], cluster_centroids[j], cluster_centroids[k]]
    direction_deg = _principal_axis_angle_deg(triple_points)
    reference_point = (
        sum(p[0] for p in triple_points) / 3,
        sum(p[1] for p in triple_points) / 3,
    )

    intersection, nearest_dist = _intersect_line_with_centerline(
        centerline_points, reference_point, direction_deg, flag_position)
    if intersection is None:
        raise ValueError(
            f"extractDirection: pole identified (direction {direction_deg:.2f} deg, "
            f"reference point {reference_point}) but its line does not intersect the "
            f"centerline anywhere; nearest centerline point is {nearest_dist:.2f}pt away"
        )
    return intersection


def extract_direction(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    start_line_icon = track_object.get("startLineIcon")
    control_line_icon = track_object.get("controlLineIcon")
    centerline = track_object.get("centerline")
    if not start_line_icon or not control_line_icon:
        raise ValueError(
            "extractDirection: trackObject.startLineIcon/controlLineIcon missing -- "
            "extract_icons must run before extract_direction"
        )
    if not centerline:
        raise ValueError(
            "extractDirection: trackObject.centerline missing -- extract_centerline must "
            "run before extract_direction"
        )

    heading_deg = _compute_heading_deg(_triangles_of(start_line_icon))

    control_line_tris = _triangles_of(control_line_icon)
    centerline_points = _centerline_points(centerline)
    flag_position = _bbox_midpoint(control_line_icon["bbox"])
    control_line_point = _resolve_control_line_point(
        control_line_tris, centerline_points, flag_position)

    oriented = orient_to_travel(centerline_points, control_line_point, heading_deg)

    new_track_object = {
        **track_object,
        "centerline": {**centerline, "points": [{"x": x, "y": y} for x, y in oriented]},
        "directionOfTravel": heading_deg,
        "centerlineReversed": oriented is not centerline_points,
        "controlLinePosition": {"x": control_line_point[0], "y": control_line_point[1]},
    }

    return {"trackObject": new_track_object, "elementsObject": list(elements)}
