from __future__ import annotations

import math
from collections import Counter

Point = tuple[float, float]
Triangle = tuple[Point, Point, Point]

BLACK_FILL_COLOUR = 0.0
ALTITUDE_MODE_BUCKET = 0.1


def is_black_centerline_triangle(obj: dict) -> bool:
    return (
        "text" not in obj
        and bool(obj["fill"])
        and obj["non_stroking_color"] == BLACK_FILL_COLOUR
        and len(obj["pts"]) == 3
    )


def _dist(p: Point, q: Point) -> float:
    return math.hypot(p[0] - q[0], p[1] - q[1])


def _sub(p: Point, q: Point) -> Point:
    return (p[0] - q[0], p[1] - q[1])


def _dot(a: Point, b: Point) -> float:
    return a[0] * b[0] + a[1] * b[1]


def _altitude_and_foot(t: Triangle, apex_idx: int = 1) -> tuple[float, Point]:
    base_idx = [i for i in range(3) if i != apex_idx]
    v_apex = t[apex_idx]
    v0, v2 = t[base_idx[0]], t[base_idx[1]]
    base = _sub(v2, v0)
    base_len2 = _dot(base, base)
    param = _dot(_sub(v_apex, v0), base) / base_len2 if base_len2 > 0 else 0.0
    foot = (v0[0] + param * base[0], v0[1] + param * base[1])
    return _dist(v_apex, foot), foot


def mode_altitude(triangles: list[Triangle], bucket: float = ALTITUDE_MODE_BUCKET) -> float:
    altitudes = [_altitude_and_foot(t)[0] for t in triangles]
    rounded = Counter(round(h / bucket) * bucket for h in altitudes)
    return rounded.most_common(1)[0][0]
