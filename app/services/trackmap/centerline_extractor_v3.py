"""Centerline extractor v3."""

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

VERTEX_SHARE_TOL = 1.0
ALTITUDE_FILTER_TOL = 0.25


def _shares_any_vertex(t1: Triangle, t2: Triangle, tol: float = VERTEX_SHARE_TOL) -> bool:
    return any(_dist(p, q) < tol for p in t1 for q in t2)


def find_track_endpoint_index(black: list[Triangle], tol: float = VERTEX_SHARE_TOL) -> int:
    t0 = black[0]
    matches = [i for i, t in enumerate(black) if i != 0 and _shares_any_vertex(t, t0, tol)]
    if not matches:
        raise ValueError("triangle 0 shares no vertex with any other triangle in the family")
    return max(matches)


@dataclass
class V3Result:
    slug: str
    n_black_triangles: int
    endpoint_index: int
    n_track_triangles: int
    n_tail_triangles: int
    mode_altitude: float
    n_even_before_filter: int
    n_odd_before_filter: int
    n_even_after_filter: int
    n_odd_after_filter: int
    sanity_mean_altitude: float
    sanity_stddev_altitude: float
    even_centerline: list[Point]
    odd_centerline: list[Point]
    tail_triangles: list[Triangle]


def extract_v3(pdf_path: str) -> V3Result:
    import statistics

    extraction = extract_full_circuit_map_page(pdf_path)
    black = extract_black_triangle_family(extraction.curves)

    x = find_track_endpoint_index(black)
    track = black[:x + 1]
    tail = black[x + 1:]

    even = track[0::2]
    odd = track[1::2]

    mode = mode_altitude(track)

    def passes(t: Triangle) -> bool:
        return abs(_altitude_and_foot(t)[0] - mode) <= ALTITUDE_FILTER_TOL

    even_pass = [t for t in even if passes(t)]
    odd_pass = [t for t in odd if passes(t)]

    all_pass_altitudes = [_altitude_and_foot(t)[0] for t in even_pass + odd_pass]
    sanity_mean = statistics.mean(all_pass_altitudes)
    sanity_stddev = statistics.pstdev(all_pass_altitudes)

    even_centerline = [_midpoint(t[1], _altitude_and_foot(t)[1]) for t in even_pass]
    odd_centerline = [_midpoint(t[1], _altitude_and_foot(t)[1]) for t in odd_pass]

    return V3Result(
        slug=extraction.circuit_name,
        n_black_triangles=len(black),
        endpoint_index=x,
        n_track_triangles=len(track),
        n_tail_triangles=len(tail),
        mode_altitude=mode,
        n_even_before_filter=len(even),
        n_odd_before_filter=len(odd),
        n_even_after_filter=len(even_pass),
        n_odd_after_filter=len(odd_pass),
        sanity_mean_altitude=sanity_mean,
        sanity_stddev_altitude=sanity_stddev,
        even_centerline=even_centerline,
        odd_centerline=odd_centerline,
        tail_triangles=tail,
    )
