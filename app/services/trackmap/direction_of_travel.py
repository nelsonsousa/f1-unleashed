"""Direction of travel."""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.services.trackmap.centerline_extractor import Point, Triangle, _altitude_and_foot
from app.services.trackmap.checkered_flag_matcher import (
    START_LINE_LABEL,
    CheckeredFlagNotFoundError,
    find_legend_icon_match,
)
from app.services.trackmap.track_marker_extractor import _triangle_area

BBox = tuple[float, float, float, float]


@dataclass
class DirectionOfTravel:
    resolved: bool
    reason: str
    start_line_bbox: BBox | None = None
    triangle_areas: tuple[float, float, float] | None = None
    odd_triangle_index: int | None = None
    odd_triangle: Triangle | None = None
    altitudes: tuple[float, float, float] | None = None
    foot_point: Point | None = None
    vertex_point: Point | None = None
    heading_deg: float | None = None
    heading_convention: str | None = None


def _find_odd_one_out(areas: tuple[float, float, float]) -> int:
    diff_sums = [
        sum(abs(areas[i] - areas[j]) for j in range(3) if j != i)
        for i in range(3)
    ]
    return max(range(3), key=lambda i: diff_sums[i])


def resolve_direction_of_travel(strings: list[dict], curves: list[dict], slug: str,
                                 claimed: set[Triangle] | None = None) -> DirectionOfTravel:
    try:
        _icon, winner = find_legend_icon_match(strings, curves, slug, START_LINE_LABEL,
                                                claimed=claimed)
    except CheckeredFlagNotFoundError as exc:
        return DirectionOfTravel(
            resolved=False,
            reason=f"START LINE icon match unavailable, cannot determine direction of "
                   f"travel: {exc}")

    tris = winner.tris
    if len(tris) != 3:
        return DirectionOfTravel(
            resolved=False,
            reason=f"START LINE on-page match (bbox={winner.bbox}) has {len(tris)} "
                   f"triangles, not the 3 the algorithm requires -- refusing to guess "
                   f"which are the odd one out.",
            start_line_bbox=winner.bbox)

    areas = (_triangle_area(tris[0]), _triangle_area(tris[1]), _triangle_area(tris[2]))
    odd_idx = _find_odd_one_out(areas)

    odd_triangle = tris[odd_idx]
    altitudes = tuple(_altitude_and_foot(odd_triangle, apex_idx=i)[0] for i in range(3))
    smallest_apex_idx = min(range(3), key=lambda i: altitudes[i])
    _length, foot_point = _altitude_and_foot(odd_triangle, apex_idx=smallest_apex_idx)
    vertex_point = odd_triangle[smallest_apex_idx]

    heading_deg = math.degrees(math.atan2(vertex_point[1] - foot_point[1],
                                           vertex_point[0] - foot_point[0])) % 360.0

    reason = (f"START LINE on-page match (bbox={winner.bbox}) resolved: triangle areas "
              f"{areas}, odd one out is triangle index {odd_idx} (area "
              f"{areas[odd_idx]:.6f}), its 3 altitudes {altitudes}, smallest is apex "
              f"index {smallest_apex_idx} (altitude {altitudes[smallest_apex_idx]:.6f}) "
              f"-- heading {heading_deg:.2f} deg from foot {foot_point} toward vertex "
              f"{vertex_point}.")

    return DirectionOfTravel(
        resolved=True,
        reason=reason,
        start_line_bbox=winner.bbox,
        triangle_areas=areas,
        odd_triangle_index=odd_idx,
        odd_triangle=odd_triangle,
        altitudes=altitudes,
        foot_point=foot_point,
        vertex_point=vertex_point,
        heading_deg=heading_deg,
        heading_convention="atan2(dy, dx) in raw PDF page coordinates (no y-flip), "
                            "normalised to [0, 360) degrees",
    )
