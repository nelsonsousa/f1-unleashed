"""Centerline extractor v2."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from app.services.trackmap.centerline_extractor import (
    Point,
    Triangle,
    _altitude_and_foot,
    _dist,
    _midpoint,
    _shares_edge,
    _sub,
    extract_black_triangle_family,
    mode_altitude,
)
from app.services.trackmap.page_object_extractor import extract_full_circuit_map_page

COARSE_ALTITUDE_REL_MIN = 0.3
COARSE_ALTITUDE_REL_MAX = 1.4
FIXED_TOL_REL = 0.7
JUMP_WINDOW = 5
JUMP_REL_TOL = 0.7
CHAIN_CLOSE_GUARD = 2
CHORD_PROXY_CONSTANT = 0.07
CHORD_PROXY_STEP = 2
RESAMPLE_POINTS = 400


def side_sign(t: Triangle) -> int:
    v0, v1, v2 = t
    cross = (v2[0] - v0[0]) * (v1[1] - v0[1]) - (v2[1] - v0[1]) * (v1[0] - v0[0])
    return 1 if cross > 0 else -1


def coarse_outline_family(black: list[Triangle], rel_min: float = COARSE_ALTITUDE_REL_MIN,
                           rel_max: float = COARSE_ALTITUDE_REL_MAX) -> list[Triangle]:
    mode = mode_altitude(black)
    lo, hi = mode * rel_min, mode * rel_max
    return [t for t in black if lo <= _altitude_and_foot(t)[0] <= hi]


def outline_median_altitude(family: list[Triangle]) -> float:
    return statistics.median(_altitude_and_foot(t)[0] for t in family)


def filter_fixed_tolerance(family: list[Triangle], median: float,
                            rel_tol: float = FIXED_TOL_REL) -> list[Triangle]:
    threshold = median * rel_tol
    return [t for t in family if _altitude_and_foot(t)[0] >= threshold]


def filter_local_jump(family: list[Triangle], window: int = JUMP_WINDOW,
                       rel_tol: float = JUMP_REL_TOL) -> list[Triangle]:
    alts = [_altitude_and_foot(t)[0] for t in family]
    n = len(alts)
    keep = []
    for i, t in enumerate(family):
        lo, hi = max(0, i - window), min(n, i + window + 1)
        neighbours = alts[lo:i] + alts[i + 1:hi]
        if not neighbours:
            keep.append(t)
            continue
        local_median = statistics.median(neighbours)
        if local_median <= 0 or alts[i] >= local_median * rel_tol:
            keep.append(t)
    return keep


STRAY_TAIL_JUMP_FACTOR = 10.0
STRAY_TAIL_MAX_TRIM_FRACTION = 0.05


def trim_stray_tail(triangles: list[Triangle]) -> list[Triangle]:
    if len(triangles) < 5:
        return triangles

    feet = [_altitude_and_foot(t)[1] for t in triangles]
    n = len(feet)
    steps = [_dist(feet[i], feet[(i + 1) % n]) for i in range(n)]
    median_step = statistics.median(steps)
    if median_step <= 0:
        return triangles

    threshold = STRAY_TAIL_JUMP_FACTOR * median_step
    break_indices = [i for i, step in enumerate(steps) if step >= threshold]
    if not break_indices:
        return triangles

    runs: list[list[Triangle]] = []
    start = 0
    for b in break_indices:
        runs.append(triangles[start:b + 1])
        start = b + 1
    runs[0] = triangles[start:] + runs[0]

    largest = max(runs, key=len)
    if len(largest) < (1 - STRAY_TAIL_MAX_TRIM_FRACTION) * len(triangles):
        return triangles

    return largest


def split_by_side(family: list[Triangle]) -> tuple[list[Triangle], list[Triangle]]:
    a: list[Triangle] = []
    b: list[Triangle] = []
    for t in family:
        (a if side_sign(t) > 0 else b).append(t)
    return a, b


CLOSURE_GAP_FACTOR = 10.0


@dataclass
class SideChainResult:
    chain: list[Triangle]
    closed: bool
    closed_manually: bool
    discontinuities: int
    start_end_gap: float
    median_spacing: float


def trace_and_close_side(triangles: list[Triangle], allow_manual_close: bool = False,
                          gap_factor: float = CLOSURE_GAP_FACTOR) -> SideChainResult:
    if len(triangles) < 3:
        raise ValueError(f"need at least 3 triangles per side to trace a loop, got {len(triangles)}")

    chain = list(triangles)
    feet = [_altitude_and_foot(t)[1] for t in chain]
    spacings = [_dist(feet[i - 1], feet[i]) for i in range(1, len(feet))]
    median_spacing = statistics.median(spacings) if spacings else 0.0

    discontinuities = 0
    prev_dist = spacings[0] if spacings else None
    for d in spacings[1:]:
        if prev_dist is not None and prev_dist > 0 and d > 5 * prev_dist:
            discontinuities += 1
        prev_dist = d

    start_end_gap = _dist(feet[0], feet[-1])
    threshold = median_spacing * gap_factor if median_spacing > 0 else 0.0
    closed = start_end_gap <= threshold
    closed_manually = False
    if not closed and allow_manual_close:
        closed, closed_manually = True, True

    return SideChainResult(chain=chain, closed=closed, closed_manually=closed_manually,
                            discontinuities=discontinuities, start_end_gap=start_end_gap,
                            median_spacing=median_spacing)


def build_side_centerline(chain: list[Triangle]) -> list[Point]:
    points = []
    for t in chain:
        _, foot = _altitude_and_foot(t)
        points.append(_midpoint(t[1], foot))
    return points


def _polygon_signed_area(points: list[Point]) -> float:
    total = 0.0
    n = len(points)
    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]
        total += x0 * y1 - x1 * y0
    return total / 2.0


def _arclength_fractions(points: list[Point]) -> list[float]:
    n = len(points)
    cum = [0.0]
    for i in range(1, n):
        cum.append(cum[-1] + _dist(points[i - 1], points[i]))
    total = cum[-1] + _dist(points[-1], points[0])
    if total == 0:
        return [0.0] * n
    return [c / total for c in cum]


def resample_closed_by_arclength(points: list[Point], n: int) -> list[Point]:
    fractions = _arclength_fractions(points)
    extended_points = points + [points[0]]
    extended_fractions = fractions + [1.0]

    out = []
    for k in range(n):
        target = k / n
        j = 0
        while j < len(extended_fractions) - 1 and extended_fractions[j + 1] < target:
            j += 1
        f0, f1 = extended_fractions[j], extended_fractions[j + 1]
        p0, p1 = extended_points[j], extended_points[j + 1]
        if f1 == f0:
            out.append(p0)
        else:
            t = (target - f0) / (f1 - f0)
            out.append((p0[0] + t * (p1[0] - p0[0]), p0[1] + t * (p1[1] - p0[1])))
    return out


def _best_phase_shift(a: list[Point], b: list[Point]) -> tuple[int, bool]:
    n = len(a)
    best_shift, best_reversed, best_cost = 0, False, float("inf")
    for reversed_ in (False, True):
        candidate = list(reversed(b)) if reversed_ else b
        for shift in range(n):
            cost = sum(_dist(a[i], candidate[(i + shift) % n]) ** 2 for i in range(0, n, 4))
            if cost < best_cost:
                best_cost, best_shift, best_reversed = cost, shift, reversed_
    return best_shift, best_reversed


def combine_sides(centerline_a: list[Point], centerline_b: list[Point],
                   n: int = RESAMPLE_POINTS) -> tuple[list[Point], list[Point], list[Point]]:
    resampled_a = resample_closed_by_arclength(centerline_a, n)
    resampled_b = resample_closed_by_arclength(centerline_b, n)

    if _polygon_signed_area(resampled_a) * _polygon_signed_area(resampled_b) < 0:
        resampled_b = list(reversed(resampled_b))

    shift, reversed_ = _best_phase_shift(resampled_a, resampled_b)
    aligned_b = list(reversed(resampled_b)) if reversed_ else resampled_b
    aligned_b = aligned_b[shift:] + aligned_b[:shift]

    combined = [_midpoint(pa, pb) for pa, pb in zip(resampled_a, aligned_b)]
    return combined, resampled_a, aligned_b


def side_discrepancy(resampled_a: list[Point], resampled_b: list[Point]) -> list[float]:
    return [_dist(pa, pb) for pa, pb in zip(resampled_a, resampled_b)]


def turning_number(points: list[Point]) -> float:
    n = len(points)
    total = 0.0
    for i in range(n):
        p_prev = points[i - 1]
        p_cur = points[i]
        p_next = points[(i + 1) % n]
        v1 = _sub(p_cur, p_prev)
        v2 = _sub(p_next, p_cur)
        cross = v1[0] * v2[1] - v1[1] * v2[0]
        dot = v1[0] * v2[0] + v1[1] * v2[1]
        total += math.atan2(cross, dot)
    return total / (2 * math.pi)


def discrete_curvature(points: list[Point]) -> list[float]:
    n = len(points)
    out = []
    for i in range(n):
        p0, p1, p2 = points[i - 1], points[i], points[(i + 1) % n]
        area2 = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
        d01, d12, d02 = _dist(p0, p1), _dist(p1, p2), _dist(p0, p2)
        denom = d01 * d12 * d02
        out.append(0.0 if denom == 0 else 2 * area2 / denom)
    return out


def chord_curvature_proxy(points: list[Point], step: int = CHORD_PROXY_STEP,
                           constant: float = CHORD_PROXY_CONSTANT) -> list[float]:
    n = len(points)
    out = []
    for i in range(n):
        chord = _dist(points[i - step], points[(i + step) % n])
        out.append(0.0 if chord == 0 else constant / chord)
    return out


@dataclass
class SideReport:
    n_triangles: int
    closed: bool
    closed_manually: bool
    discontinuities: int
    turning_number: float
    start_end_gap: float
    median_spacing: float


@dataclass
class CenterlineExtractionV2:
    slug: str
    n_black_triangles: int
    n_coarse_family: int
    median_altitude: float
    n_fixed_tolerance: int
    n_local_jump: int
    filter_used: str
    side_a: SideReport
    side_b: SideReport
    combined_centerline: list[Point]
    resampled_side_a: list[Point]
    resampled_side_b: list[Point]
    side_discrepancy: list[float]
    curvature: list[float]
    chord_proxy: list[float]


def extract_centerline_v2(pdf_path: str, filter_mode: str = "fixed_tolerance",
                           allow_manual_close: bool = False) -> CenterlineExtractionV2:
    extraction = extract_full_circuit_map_page(pdf_path)
    black = extract_black_triangle_family(extraction.curves)
    coarse = coarse_outline_family(black)
    median = outline_median_altitude(coarse)

    if filter_mode == "fixed_tolerance":
        filtered = filter_fixed_tolerance(coarse, median)
    elif filter_mode == "local_jump":
        filtered = filter_local_jump(coarse)
    else:
        raise ValueError(f"unknown filter_mode {filter_mode!r}")

    side_a_triangles, side_b_triangles = split_by_side(filtered)
    side_a_triangles = trim_stray_tail(side_a_triangles)
    side_b_triangles = trim_stray_tail(side_b_triangles)

    result_a = trace_and_close_side(side_a_triangles, allow_manual_close=allow_manual_close)
    result_b = trace_and_close_side(side_b_triangles, allow_manual_close=allow_manual_close)

    centerline_a = build_side_centerline(result_a.chain)
    centerline_b = build_side_centerline(result_b.chain)

    combined, resampled_a, resampled_b = combine_sides(centerline_a, centerline_b)
    discrepancy = side_discrepancy(resampled_a, resampled_b)
    curvature = discrete_curvature(combined)
    chord_proxy = chord_curvature_proxy(combined)

    side_a_report = SideReport(
        n_triangles=len(side_a_triangles), closed=result_a.closed,
        closed_manually=result_a.closed_manually, discontinuities=result_a.discontinuities,
        turning_number=turning_number(centerline_a) if len(centerline_a) >= 3 else float("nan"),
        start_end_gap=result_a.start_end_gap, median_spacing=result_a.median_spacing)
    side_b_report = SideReport(
        n_triangles=len(side_b_triangles), closed=result_b.closed,
        closed_manually=result_b.closed_manually, discontinuities=result_b.discontinuities,
        turning_number=turning_number(centerline_b) if len(centerline_b) >= 3 else float("nan"),
        start_end_gap=result_b.start_end_gap, median_spacing=result_b.median_spacing)

    return CenterlineExtractionV2(
        slug=extraction.circuit_name,
        n_black_triangles=len(black),
        n_coarse_family=len(coarse),
        median_altitude=median,
        n_fixed_tolerance=len(filter_fixed_tolerance(coarse, median)),
        n_local_jump=len(filter_local_jump(coarse)),
        filter_used=filter_mode,
        side_a=side_a_report,
        side_b=side_b_report,
        combined_centerline=combined,
        resampled_side_a=resampled_a,
        resampled_side_b=resampled_b,
        side_discrepancy=discrepancy,
        curvature=curvature,
        chord_proxy=chord_proxy,
    )


def _bounds(*point_lists: list[Point]) -> tuple[float, float, float, float]:
    xs = [p[0] for pts in point_lists for p in pts]
    ys = [p[1] for pts in point_lists for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def render_track_svg(result: CenterlineExtractionV2) -> str:
    x0, y0, x1, y1 = _bounds(result.resampled_side_a, result.resampled_side_b, result.combined_centerline)
    pad = 5.0
    vx, vy = x0 - pad, y0 - pad
    vw, vh = (x1 - x0) + 2 * pad, (y1 - y0) + 2 * pad

    def to_svg_y(y: float) -> float:
        return (y0 - pad) + (y1 + pad) - y

    def polyline(points: list[Point], colour: str, width: float = 1.0) -> str:
        pts = " ".join(f"{p[0]:.3f},{to_svg_y(p[1]):.3f}" for p in points + [points[0]])
        return f'<polyline points="{pts}" fill="none" stroke="{colour}" stroke-width="{width}"/>'

    parts = [f'<svg viewBox="{vx} {vy} {vw} {vh}" xmlns="http://www.w3.org/2000/svg">']
    parts.append(polyline(result.resampled_side_a, "lightgray", 0.5))
    parts.append(polyline(result.resampled_side_b, "darkgray", 0.5))
    parts.append(polyline(result.combined_centerline, "orange", 1.2))
    parts.append("</svg>")
    return "\n".join(parts)


def render_curvature_chart_svg(curvature: list[float], chord_proxy: list[float], title: str) -> str:
    width, height = 900, 300
    pad_left, pad_bottom, pad_top, pad_right = 55, 40, 30, 15
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom
    n = len(curvature)
    y0, y1 = min(curvature), max(curvature)
    if y1 == y0:
        y1 = y0 + 1

    def sx(i: int) -> float:
        return pad_left + i / (n - 1) * plot_w

    def sy(y: float) -> float:
        return pad_top + plot_h - (y - y0) / (y1 - y0) * plot_h

    kappa_pts = " ".join(f"{sx(i):.2f},{sy(k):.2f}" for i, k in enumerate(curvature))
    chord_pts = " ".join(f"{sx(i):.2f},{sy(c):.2f}" for i, c in enumerate(chord_proxy))
    parts = [
        f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">',
        f'<rect width="{width}" height="{height}" fill="white"/>',
        f'<text x="{width/2}" y="18" font-size="14" text-anchor="middle" '
        f'font-family="sans-serif">{title}</text>',
        f'<line x1="{pad_left}" y1="{pad_top+plot_h}" x2="{pad_left+plot_w}" '
        f'y2="{pad_top+plot_h}" stroke="black" stroke-width="1"/>',
        f'<line x1="{pad_left}" y1="{pad_top}" x2="{pad_left}" y2="{pad_top+plot_h}" '
        f'stroke="black" stroke-width="1"/>',
        f'<text x="8" y="{pad_top+8}" font-size="9" font-family="sans-serif">{y1:.3f}</text>',
        f'<text x="8" y="{pad_top+plot_h}" font-size="9" font-family="sans-serif">{y0:.3f}</text>',
        f'<polyline points="{kappa_pts}" fill="none" stroke="steelblue" stroke-width="1"/>',
        f'<polyline points="{chord_pts}" fill="none" stroke="crimson" stroke-width="0.7" '
        f'stroke-dasharray="2,2"/>',
        "</svg>",
    ]
    return "\n".join(parts)
