"""Centerline extractor."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from app.services.trackmap.page_object_extractor import extract_full_circuit_map_page
from app.trackmap_core.triangles import (
    BLACK_FILL_COLOUR,
    Point,
    Triangle,
    _altitude_and_foot,
    _dist,
    _dot,
    _sub,
    mode_altitude,
)

ALTITUDE_FILTER_TOL = 0.5
EDGE_SHARE_TOL = 0.1
CHAIN_CLOSE_GUARD = 2


def _midpoint(p: Point, q: Point) -> Point:
    return ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2)


def extract_black_triangle_family(curves: list[dict]) -> list[Triangle]:
    return [
        tuple(obj["pts"])
        for obj in curves
        if obj["fill"] and obj["non_stroking_color"] == BLACK_FILL_COLOUR and len(obj["pts"]) == 3
    ]


def _dot_v1_v2(t: Triangle) -> float:
    v0, v1, v2 = t
    return _dot(_sub(v1, v0), _sub(v2, v0))


def _angle_deg(t: Triangle) -> float:
    v0, v1, v2 = t
    mag1 = _dist(v0, v1)
    mag2 = _dist(v0, v2)
    if mag1 == 0 or mag2 == 0:
        return 0.0
    cos_theta = _dot_v1_v2(t) / (mag1 * mag2)
    cos_theta = max(-1.0, min(1.0, cos_theta))
    return math.degrees(math.acos(cos_theta))


def filter_by_altitude(triangles: list[Triangle], mode: float,
                        tol: float = ALTITUDE_FILTER_TOL) -> list[Triangle]:
    return [t for t in triangles if abs(_altitude_and_foot(t)[0] - mode) <= tol]


def _shares_edge(t1: Triangle, t2: Triangle, tol: float = EDGE_SHARE_TOL) -> bool:
    shared = sum(1 for p in t1 for q in t2 if _dist(p, q) < tol)
    return shared >= 2


@dataclass
class ChainResult:
    chain: list[Triangle]
    closed: bool
    discontinuities: int


def trace_closed_chain(triangles: list[Triangle]) -> ChainResult:
    if len(triangles) < 3:
        raise ValueError(f"need at least 3 filtered triangles to trace a loop, got {len(triangles)}")

    first = triangles[0]
    chain = [first]
    discontinuities = 0
    prev_dist = None
    for i in range(1, len(triangles)):
        t = triangles[i]
        d = _dist(_altitude_and_foot(chain[-1])[1], _altitude_and_foot(t)[1])
        if prev_dist is not None and prev_dist > 0 and d > 5 * prev_dist:
            discontinuities += 1
        prev_dist = d
        chain.append(t)
        if i >= CHAIN_CLOSE_GUARD and _shares_edge(t, first):
            return ChainResult(chain=chain, closed=True, discontinuities=discontinuities)

    return ChainResult(chain=chain, closed=False, discontinuities=discontinuities)


def build_centerline(chain: list[Triangle]) -> list[Point]:
    points = []
    for t in chain:
        _, foot = _altitude_and_foot(t)
        points.append(_midpoint(t[1], foot))
    return points


def build_edge_chains(chain: list[Triangle]) -> tuple[list[Point], list[Point]]:
    v0_chain = [t[0] for t in chain]
    v1_chain = [t[1] for t in chain]
    return v0_chain, v1_chain


def compute_angles_and_arclength(chain: list[Triangle],
                                  centerline: list[Point]) -> tuple[list[float], list[float]]:
    angles = [_angle_deg(t) for t in chain]
    arclength = [0.0]
    for i in range(1, len(centerline)):
        arclength.append(arclength[-1] + _dist(centerline[i - 1], centerline[i]))
    return angles, arclength


def _bounds(*point_lists: list[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for pts in point_lists for p in pts]
    ys = [p[1] for pts in point_lists for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def render_track_svg(v0_chain: list[Point], v1_chain: list[Point],
                      centerline: list[Point]) -> str:
    x0, y0, x1, y1 = _bounds(v0_chain, v1_chain, centerline)
    pad = 1.0
    vx, vy = x0 - pad, y0 - pad
    vw, vh = (x1 - x0) + 2 * pad, (y1 - y0) + 2 * pad

    def to_svg_y(y: float) -> float:
        return (y0 - pad) + (y1 + pad) - y

    def polyline(points: list[Point], colour: str) -> str:
        pts = " ".join(f"{p[0]:.3f},{to_svg_y(p[1]):.3f}" for p in points)
        return f'<polyline points="{pts}" fill="none" stroke="{colour}" stroke-width="1"/>'

    def dots(points: list[Point], colour: str) -> str:
        return "".join(
            f'<circle cx="{p[0]:.3f}" cy="{to_svg_y(p[1]):.3f}" r="1" fill="{colour}"/>'
            for p in points
        )

    parts = [f'<svg viewBox="{vx} {vy} {vw} {vh}" xmlns="http://www.w3.org/2000/svg">']
    parts.append(polyline(v0_chain, "black"))
    parts.append(dots(v0_chain, "black"))
    parts.append(polyline(v1_chain, "black"))
    parts.append(dots(v1_chain, "black"))
    parts.append(polyline(centerline, "orange"))
    parts.append(dots(centerline, "orange"))
    parts.append("</svg>")
    return "\n".join(parts)


def render_angle_chart_svg(arclength: list[float], angles: list[float], title: str) -> str:
    width, height = 900, 300
    pad_left, pad_bottom, pad_top, pad_right = 55, 40, 30, 15
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom
    x0, x1 = min(arclength), max(arclength)
    y0, y1 = min(angles), max(angles)
    if x1 == x0:
        x1 = x0 + 1
    if y1 == y0:
        y1 = y0 + 1

    def sx(x: float) -> float:
        return pad_left + (x - x0) / (x1 - x0) * plot_w

    def sy(y: float) -> float:
        return pad_top + plot_h - (y - y0) / (y1 - y0) * plot_h

    pts = " ".join(f"{sx(x):.2f},{sy(y):.2f}" for x, y in zip(arclength, angles))
    parts = [
        f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        f'<text x="{width/2}" y="18" font-size="14" text-anchor="middle" '
        f'font-family="sans-serif">{title}</text>',
        f'<line x1="{pad_left}" y1="{pad_top+plot_h}" x2="{pad_left+plot_w}" '
        f'y2="{pad_top+plot_h}" stroke="black" stroke-width="1"/>',
        f'<line x1="{pad_left}" y1="{pad_top}" x2="{pad_left}" y2="{pad_top+plot_h}" '
        f'stroke="black" stroke-width="1"/>',
        f'<text x="8" y="{pad_top+8}" font-size="9" font-family="sans-serif">{y1:.1f}</text>',
        f'<text x="8" y="{pad_top+plot_h}" font-size="9" font-family="sans-serif">{y0:.1f}</text>',
        f'<text x="{pad_left}" y="{pad_top+plot_h+14}" font-size="9" '
        f'font-family="sans-serif">{x0:.0f}</text>',
        f'<text x="{pad_left+plot_w-20}" y="{pad_top+plot_h+14}" font-size="9" '
        f'font-family="sans-serif">{x1:.0f}</text>',
        f'<polyline points="{pts}" fill="none" stroke="steelblue" stroke-width="1"/>',
        "</svg>",
    ]
    return "\n".join(parts)


@dataclass
class CenterlineExtraction:
    slug: str
    n_black_triangles: int
    mode_altitude: float
    n_filtered_triangles: int
    chain_closed: bool
    chain_length: int
    discontinuities: int
    track_svg: str
    angle_chart_svg: str


def extract_centerline_and_chart(pdf_path: str) -> CenterlineExtraction:
    extraction = extract_full_circuit_map_page(pdf_path)
    black = extract_black_triangle_family(extraction.curves)
    mode = mode_altitude(black)
    filtered = filter_by_altitude(black, mode)

    result = trace_closed_chain(filtered)
    if not result.closed:
        raise ValueError(
            f"black outline chain never closed back to its first triangle "
            f"({len(result.chain)} triangles walked, {result.discontinuities} "
            f"discontinuities seen)"
        )

    centerline = build_centerline(result.chain)
    v0_chain, v1_chain = build_edge_chains(result.chain)
    angles, arclength = compute_angles_and_arclength(result.chain, centerline)

    track_svg = render_track_svg(v0_chain, v1_chain, centerline)
    chart_title = f"{extraction.circuit_name}: corner angle vs centreline arc-length"
    angle_chart_svg = render_angle_chart_svg(arclength, angles, chart_title)

    return CenterlineExtraction(
        slug=extraction.circuit_name,
        n_black_triangles=len(black),
        mode_altitude=mode,
        n_filtered_triangles=len(filtered),
        chain_closed=result.closed,
        chain_length=len(result.chain),
        discontinuities=result.discontinuities,
        track_svg=track_svg,
        angle_chart_svg=angle_chart_svg,
    )
