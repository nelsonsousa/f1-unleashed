"""Centerline raw split."""

from __future__ import annotations

from dataclasses import dataclass

from app.services.trackmap.centerline_extractor import (
    Point,
    Triangle,
    _altitude_and_foot,
    _midpoint,
    extract_black_triangle_family,
)
from app.services.trackmap.centerline_extractor_v2 import (
    coarse_outline_family,
    filter_fixed_tolerance,
    outline_median_altitude,
)
from app.services.trackmap.page_object_extractor import extract_full_circuit_map_page


@dataclass
class RawSplitResult:
    slug: str
    n_black_triangles: int
    n_coarse_family: int
    n_filtered: int
    median_altitude: float
    even: list[Point]
    odd: list[Point]


def filtered_centerline_points(pdf_path: str) -> tuple[str, list[Triangle], float, int, int]:
    extraction = extract_full_circuit_map_page(pdf_path)
    black = extract_black_triangle_family(extraction.curves)
    coarse = coarse_outline_family(black)
    median = outline_median_altitude(coarse)
    filtered = filter_fixed_tolerance(coarse, median)
    return extraction.circuit_name, black, coarse, filtered, median


def raw_even_odd_split(pdf_path: str) -> RawSplitResult:
    slug, black, coarse, filtered, median = filtered_centerline_points(pdf_path)
    points = [_midpoint(t[1], _altitude_and_foot(t)[1]) for t in filtered]
    return RawSplitResult(
        slug=slug,
        n_black_triangles=len(black),
        n_coarse_family=len(coarse),
        n_filtered=len(filtered),
        median_altitude=median,
        even=points[0::2],
        odd=points[1::2],
    )


def _bounds(*point_lists: list[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for pts in point_lists for p in pts]
    ys = [p[1] for pts in point_lists for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def render_open_split_svg(result: RawSplitResult) -> str:
    x0, y0, x1, y1 = _bounds(result.even, result.odd)
    pad = 5.0
    vx, vy = x0 - pad, y0 - pad
    vw, vh = (x1 - x0) + 2 * pad, (y1 - y0) + 2 * pad

    def to_svg_y(y: float) -> float:
        return (y0 - pad) + (y1 + pad) - y

    def polyline_open(points: list[Point], colour: str) -> str:
        pts = " ".join(f"{p[0]:.3f},{to_svg_y(p[1]):.3f}" for p in points)
        return f'<polyline points="{pts}" fill="none" stroke="{colour}" stroke-width="0.5"/>'

    def endpoint_markers(points: list[Point], colour: str) -> str:
        if not points:
            return ""
        sx, sy = points[0]
        ex, ey = points[-1]
        return (
            f'<circle cx="{sx:.3f}" cy="{to_svg_y(sy):.3f}" r="3" fill="none" '
            f'stroke="{colour}" stroke-width="1"/>'
            f'<circle cx="{ex:.3f}" cy="{to_svg_y(ey):.3f}" r="1.5" fill="{colour}"/>'
        )

    title = (f"{result.slug} -- even (blue, n={len(result.even)}) / "
             f"odd (red, n={len(result.odd)}), no closure applied")
    parts = [f'<svg viewBox="{vx} {vy} {vw} {vh}" xmlns="http://www.w3.org/2000/svg">']
    parts.append(f'<text x="{vx + 2}" y="{vy + 8}" font-size="5" '
                 f'font-family="sans-serif">{title}</text>')
    parts.append(polyline_open(result.even, "blue"))
    parts.append(polyline_open(result.odd, "red"))
    parts.append(endpoint_markers(result.even, "blue"))
    parts.append(endpoint_markers(result.odd, "red"))
    parts.append("</svg>")
    return "\n".join(parts)
