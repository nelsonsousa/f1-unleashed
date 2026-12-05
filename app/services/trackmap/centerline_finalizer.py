"""Centerline finalizer."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from app.services.trackmap.centerline_extractor import (
    Point,
    extract_black_triangle_family,
)
from app.services.trackmap.centerline_extractor_v4 import extract_v4_from_black_triangles
from app.services.trackmap.page_object_extractor import extract_circuit_data
from app.services.trackmap.straight_mode_zone_extractor import (
    CenterlineProjection,
    _cumulative_arc_lengths,
    _project_to_centerline,
)
from app.services.trackmap.track_marker_extractor import _resolve_control_line_via_pole


@dataclass
class FinalizedCenterline:
    slug: str
    resolved: bool
    reason: str
    points: list[Point] | None = None
    cumulative_arc_length_pdf: list[float] | None = None
    cumulative_arc_length_m: list[float] | None = None
    total_length_pdf: float | None = None
    total_length_m: float | None = None
    panel_length_text: str | None = None
    panel_length_m: float | None = None
    scale_m_per_pdf_unit: float | None = None
    control_line_point_pdf: Point | None = None


def _find_control_line_insertion(centerline: list[Point], control_point: Point
                                  ) -> tuple[int, float, Point]:
    n = len(centerline)
    best: tuple[float, int, float, Point] | None = None
    for i in range(n):
        a = centerline[i]
        b = centerline[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        seg_len2 = dx * dx + dy * dy
        if seg_len2 < 1e-12:
            t = 0.0
        else:
            t = ((control_point[0] - a[0]) * dx + (control_point[1] - a[1]) * dy) / seg_len2
            t = max(0.0, min(1.0, t))
        proj = (a[0] + t * dx, a[1] + t * dy)
        dist = math.hypot(control_point[0] - proj[0], control_point[1] - proj[1])
        if best is None or dist < best[0]:
            best = (dist, i, t, proj)
    assert best is not None
    _, i, t, proj = best
    if t >= 1.0 - 1e-9:
        i = (i + 1) % n
        t = 0.0
        proj = centerline[i]
    return i, t, proj


def _cut_and_restitch(centerline: list[Point], control_point: Point, seg_index: int
                       ) -> list[Point]:
    after = centerline[seg_index + 1:]
    before = centerline[:seg_index + 1]
    return [control_point] + after + before


_CIRCUIT_LENGTH_RE = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*(km|m)\b", re.IGNORECASE)


def _parse_circuit_length_m(raw_text: str) -> float:
    match = _CIRCUIT_LENGTH_RE.search(raw_text)
    if match is None:
        raise ValueError(
            f"cannot find a <number><km|m> pattern in circuit_centreline_length={raw_text!r}")
    value = float(match.group(1).replace(",", "."))
    unit = match.group(2).lower()
    return value * 1000.0 if unit == "km" else value


def cut_and_rescale(strings: list[dict], curves: list[dict], slug: str) -> FinalizedCenterline:
    black_all = extract_black_triangle_family(curves)
    v4 = extract_v4_from_black_triangles(black_all, slug)
    centerline = v4.even_centerline or v4.odd_centerline
    if not centerline:
        return FinalizedCenterline(
            slug=slug, resolved=False,
            reason="no centerline extracted (v4 result empty) -- cannot cut/restitch")

    control_line_position = _resolve_control_line_via_pole(strings, curves, slug, centerline)
    if not control_line_position.resolved:
        return FinalizedCenterline(
            slug=slug, resolved=False,
            reason=f"control line position not resolved -- cannot cut/restitch the "
                   f"centerline: {control_line_position.reason}")

    control_point = control_line_position.resolved_position
    seg_index, _t, interp_point = _find_control_line_insertion(centerline, control_point)
    restitched = _cut_and_restitch(centerline, interp_point, seg_index)

    cum_pdf = _cumulative_arc_lengths(restitched)
    total_length_pdf = cum_pdf[-1] + math.hypot(
        restitched[-1][0] - restitched[0][0], restitched[-1][1] - restitched[0][1])

    circuit_data = extract_circuit_data(strings)
    length_text = circuit_data.get("circuit_centreline_length")
    if not length_text:
        return FinalizedCenterline(
            slug=slug, resolved=False,
            reason="circuit_centreline_length not found on the circuit-data panel -- "
                   "cannot rescale to metres",
            points=restitched, cumulative_arc_length_pdf=cum_pdf,
            total_length_pdf=total_length_pdf, control_line_point_pdf=interp_point)

    try:
        panel_length_m = _parse_circuit_length_m(length_text)
    except ValueError as exc:
        return FinalizedCenterline(
            slug=slug, resolved=False,
            reason=f"could not parse circuit_centreline_length={length_text!r}: {exc}",
            points=restitched, cumulative_arc_length_pdf=cum_pdf,
            total_length_pdf=total_length_pdf, panel_length_text=length_text,
            control_line_point_pdf=interp_point)

    if total_length_pdf <= 0:
        return FinalizedCenterline(
            slug=slug, resolved=False,
            reason=f"raw (PDF-point-space) centerline length is non-positive "
                   f"({total_length_pdf}) -- cannot compute a scale",
            points=restitched, cumulative_arc_length_pdf=cum_pdf,
            total_length_pdf=total_length_pdf, panel_length_text=length_text,
            panel_length_m=panel_length_m, control_line_point_pdf=interp_point)

    scale = panel_length_m / total_length_pdf
    cum_m = [c * scale for c in cum_pdf]

    return FinalizedCenterline(
        slug=slug, resolved=True, reason="resolved",
        points=restitched,
        cumulative_arc_length_pdf=cum_pdf,
        cumulative_arc_length_m=cum_m,
        total_length_pdf=total_length_pdf,
        total_length_m=total_length_pdf * scale,
        panel_length_text=length_text,
        panel_length_m=panel_length_m,
        scale_m_per_pdf_unit=scale,
        control_line_point_pdf=interp_point,
    )


def convert_point_to_metres(finalized: FinalizedCenterline, point: Point
                             ) -> tuple[float, float, float]:
    if not finalized.resolved or finalized.points is None or finalized.cumulative_arc_length_pdf is None:
        raise ValueError(
            f"{finalized.slug}: finalized centerline is not resolved ({finalized.reason}) "
            f"-- cannot convert points against it")

    projection: CenterlineProjection = _project_to_centerline(
        finalized.points, finalized.cumulative_arc_length_pdf, point)
    arc_length_m = projection.arc_length * finalized.scale_m_per_pdf_unit
    x_m = point[0] * finalized.scale_m_per_pdf_unit
    y_m = point[1] * finalized.scale_m_per_pdf_unit
    return arc_length_m, x_m, y_m
