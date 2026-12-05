"""Centerline extractor v4."""

from __future__ import annotations

from dataclasses import dataclass

from app.services.trackmap.centerline_extractor import (
    Point,
    Triangle,
    _altitude_and_foot,
    _dist,
    _midpoint,
    extract_black_triangle_family,
    mode_altitude,
)
from app.services.trackmap.page_object_extractor import extract_full_circuit_map_page

ALTITUDE_FILTER_TOL = 0.25
VERTEX_SHARE_TOL = 1.0
INTERVAL_COVERAGE_TOL = 1e-9


def centerline_point(t: Triangle) -> Point:
    return _midpoint(t[0], t[1])


def _shares_any_vertex(t1: Triangle, t2: Triangle, tol: float = VERTEX_SHARE_TOL) -> bool:
    return any(_dist(p, q) < tol for p in t1 for q in t2)


def _triangle_bbox(t: Triangle) -> tuple[float, float, float, float]:
    xs = [p[0] for p in t]
    ys = [p[1] for p in t]
    return min(xs), min(ys), max(xs), max(ys)


def _union_bbox(b1, b2) -> tuple[float, float, float, float]:
    return (min(b1[0], b2[0]), min(b1[1], b2[1]), max(b1[2], b2[2]), max(b1[3], b2[3]))


def _clip_interval(p0: Point, p1: Point,
                    bbox: tuple[float, float, float, float]) -> tuple[float, float] | None:
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    xmin, ymin, xmax, ymax = bbox

    if dx == 0 and dy == 0:
        inside = xmin <= x0 <= xmax and ymin <= y0 <= ymax
        return (0.0, 1.0) if inside else None

    t_enter, t_exit = 0.0, 1.0
    for p, q in (
        (-dx, x0 - xmin),
        (dx, xmax - x0),
        (-dy, y0 - ymin),
        (dy, ymax - y0),
    ):
        if p == 0:
            if q < 0:
                return None
            continue
        r = q / p
        if p < 0:
            t_enter = max(t_enter, r)
        else:
            t_exit = min(t_exit, r)

    if t_enter > t_exit:
        return None
    return (t_enter, t_exit)


def _intervals_cover_unit_range(intervals: list[tuple[float, float] | None],
                                 tol: float = INTERVAL_COVERAGE_TOL) -> bool:
    present = sorted(iv for iv in intervals if iv is not None)
    if not present:
        return False
    if present[0][0] > 0.0 + tol:
        return False
    covered_end = present[0][1]
    for lo, hi in present[1:]:
        if lo > covered_end + tol:
            return False
        covered_end = max(covered_end, hi)
    return covered_end >= 1.0 - tol


def is_continuous(t1: Triangle, t2: Triangle) -> bool:
    p1 = centerline_point(t1)
    p2 = centerline_point(t2)
    interval1 = _clip_interval(p1, p2, _triangle_bbox(t1))
    interval2 = _clip_interval(p1, p2, _triangle_bbox(t2))
    return _intervals_cover_unit_range([interval1, interval2])


def split_into_components(sequence: list[Triangle]) -> list[list[Triangle]]:
    if not sequence:
        return []
    components: list[list[Triangle]] = [[sequence[0]]]
    for i in range(1, len(sequence)):
        if is_continuous(sequence[i - 1], sequence[i]):
            components[-1].append(sequence[i])
        else:
            components.append([sequence[i]])
    return components


def find_closed_component(sequence: list[Triangle]) -> tuple[list[Triangle], bool]:
    if len(sequence) < 2:
        return sequence, False

    if _shares_any_vertex(sequence[0], sequence[-1]):
        return sequence, False

    for component in split_into_components(sequence):
        if len(component) < 2:
            continue
        if _shares_any_vertex(component[0], component[-1]):
            return component, True
    components = split_into_components(sequence)
    return max(components, key=len), True


@dataclass
class V4Result:
    slug: str
    n_black_triangles: int
    mode_altitude: float
    n_even_before_filter: int
    n_odd_before_filter: int
    n_even_after_filter: int
    n_odd_after_filter: int
    used_fallback: bool
    n_components: int
    even_centerline: list[Point]
    odd_centerline: list[Point]
    even_triangles: list[Triangle]
    odd_triangles: list[Triangle]
    track_index_span: tuple[int, int]


def extract_v4_from_curves(curves: list[dict], slug: str) -> V4Result:
    black = extract_black_triangle_family(curves)
    return extract_v4_from_black_triangles(black, slug)


def extract_v4_from_black_triangles(black: list[Triangle], slug: str) -> V4Result:
    even_all = black[0::2]
    odd_all = black[1::2]

    mode = mode_altitude(black)

    def passes(t: Triangle) -> bool:
        return abs(_altitude_and_foot(t)[0] - mode) <= ALTITUDE_FILTER_TOL

    even_filtered = [(i, t) for i, t in enumerate(black) if i % 2 == 0 and passes(t)]
    odd_filtered = [(i, t) for i, t in enumerate(black) if i % 2 == 1 and passes(t)]

    merged = sorted(even_filtered + odd_filtered, key=lambda it: it[0])
    merged_triangles = [t for _, t in merged]

    accepted, used_fallback = find_closed_component(merged_triangles)
    accepted_indices = set(id(t) for t in accepted)
    n_components = len(split_into_components(merged_triangles)) if used_fallback else 1

    even_triangles = [t for i, t in merged if id(t) in accepted_indices and i % 2 == 0]
    odd_triangles = [t for i, t in merged if id(t) in accepted_indices and i % 2 == 1]

    track_raw_indices = [i for i, t in merged if id(t) in accepted_indices]
    track_index_span = (min(track_raw_indices), max(track_raw_indices))

    even_centerline = [centerline_point(t) for t in even_triangles]
    odd_centerline = [centerline_point(t) for t in odd_triangles]

    return V4Result(
        slug=slug,
        n_black_triangles=len(black),
        mode_altitude=mode,
        n_even_before_filter=len(even_all),
        n_odd_before_filter=len(odd_all),
        n_even_after_filter=sum(1 for i, _ in even_filtered),
        n_odd_after_filter=sum(1 for i, _ in odd_filtered),
        used_fallback=used_fallback,
        n_components=n_components,
        even_centerline=even_centerline,
        odd_centerline=odd_centerline,
        even_triangles=even_triangles,
        odd_triangles=odd_triangles,
        track_index_span=track_index_span,
    )


def extract_v4(pdf_path: str) -> V4Result:
    extraction = extract_full_circuit_map_page(pdf_path)
    return extract_v4_from_curves(extraction.curves, extraction.circuit_name)
