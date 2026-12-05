"""Marker distance confirmation."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.trackmap.centerline_finalizer import (
    FinalizedCenterline,
    _parse_circuit_length_m,
    convert_point_to_metres,
    cut_and_rescale,
)
from app.services.trackmap.page_object_extractor import extract_circuit_data
from app.services.trackmap.track_marker_extractor import MarkerCandidate

TOLERANCE_M = 10.0


@dataclass
class ConfirmedMarker:
    role: str
    candidate: MarkerCandidate
    measured_distance_m: float
    panel_value_m: float | None
    diff_m: float | None
    text_label_agrees: bool | None


@dataclass
class UnresolvedStep:
    step: str
    reason: str
    closest_candidate: MarkerCandidate | None = None
    closest_diff_m: float | None = None


@dataclass
class MarkerConfirmationResult:
    slug: str
    resolved: bool
    reason: str
    finalized: FinalizedCenterline | None = None
    sector1_length_m: float | None = None
    sector2_length_m: float | None = None
    sector3_length_m: float | None = None
    candidates: list[MarkerCandidate] = field(default_factory=list)
    candidate_arc_lengths_m: list[float] = field(default_factory=list)

    s1_confirmed: ConfirmedMarker | None = None
    s1_unresolved: UnresolvedStep | None = None
    s2_confirmed: ConfirmedMarker | None = None
    s2_unresolved: UnresolvedStep | None = None
    s3_wraparound_distance_m: float | None = None
    s3_wraparound_diff_m: float | None = None
    s3_confirms_control_line: bool | None = None
    control_line_marker_confirmed: ConfirmedMarker | None = None
    control_line_marker_note: str | None = None
    t_confirmed: ConfirmedMarker | None = None
    t_unresolved: UnresolvedStep | None = None


def _forward_arc_distance(from_arc_m: float, to_arc_m: float, total_length_m: float) -> float:
    return (to_arc_m - from_arc_m) % total_length_m


def _best_match(values: list[float | None], target: float, exclude: set[int]
                 ) -> tuple[int | None, float | None]:
    best_idx: int | None = None
    best_diff: float | None = None
    for i, v in enumerate(values):
        if i in exclude or v is None:
            continue
        diff = abs(v - target)
        if diff <= TOLERANCE_M and (best_diff is None or diff < best_diff):
            best_idx, best_diff = i, diff
    return best_idx, best_diff


def _closest(values: list[float | None], target: float, exclude: set[int]
             ) -> tuple[int | None, float | None]:
    best_idx: int | None = None
    best_diff: float | None = None
    for i, v in enumerate(values):
        if i in exclude or v is None:
            continue
        diff = abs(v - target)
        if best_diff is None or diff < best_diff:
            best_idx, best_diff = i, diff
    return best_idx, best_diff


def _text_label_agrees(candidate: MarkerCandidate, role: str) -> bool | None:
    if candidate.identified_role is not None:
        return candidate.identified_role == role
    if candidate.candidate_roles:
        return role in candidate.candidate_roles
    return None


def confirm_markers_by_distance(strings: list[dict], curves: list[dict], slug: str,
                                 candidates: list[MarkerCandidate]) -> MarkerConfirmationResult:
    finalized = cut_and_rescale(strings, curves, slug)
    if not finalized.resolved:
        return MarkerConfirmationResult(
            slug=slug, resolved=False,
            reason=f"finalized centerline not resolved -- cannot confirm markers by "
                   f"distance: {finalized.reason}",
            finalized=finalized)

    circuit_data = extract_circuit_data(strings)
    sector_lengths_m: dict[int, float] = {}
    sector_errors: list[str] = []
    for n in (1, 2, 3):
        key = f"sector{n}_length"
        raw = circuit_data.get(key)
        if not raw:
            sector_errors.append(f"{key} not found on the circuit-data panel")
            continue
        try:
            sector_lengths_m[n] = _parse_circuit_length_m(raw)
        except ValueError as exc:
            sector_errors.append(f"could not parse {key}={raw!r}: {exc}")
    if sector_errors:
        return MarkerConfirmationResult(
            slug=slug, resolved=False,
            reason="; ".join(sector_errors),
            finalized=finalized,
            sector1_length_m=sector_lengths_m.get(1),
            sector2_length_m=sector_lengths_m.get(2),
            sector3_length_m=sector_lengths_m.get(3))

    s1_len, s2_len, s3_len = sector_lengths_m[1], sector_lengths_m[2], sector_lengths_m[3]
    total_length_m = finalized.total_length_m
    assert total_length_m is not None

    if not candidates:
        return MarkerConfirmationResult(
            slug=slug, resolved=False,
            reason="no black marker candidates found -- cannot confirm any role by distance",
            finalized=finalized, sector1_length_m=s1_len, sector2_length_m=s2_len,
            sector3_length_m=s3_len)

    arc_lengths_m = [convert_point_to_metres(finalized, cand.centroid)[0] for cand in candidates]

    result = MarkerConfirmationResult(
        slug=slug, resolved=False, reason="in progress",
        finalized=finalized, sector1_length_m=s1_len, sector2_length_m=s2_len,
        sector3_length_m=s3_len, candidates=candidates, candidate_arc_lengths_m=arc_lengths_m)

    claimed: set[int] = set()

    s1_idx, s1_diff = _best_match(arc_lengths_m, s1_len, claimed)
    if s1_idx is None:
        closest_idx, closest_diff = _closest(arc_lengths_m, s1_len, claimed)
        result.s1_unresolved = UnresolvedStep(
            step="S1",
            reason=f"no candidate within {TOLERANCE_M}m of sector1_length={s1_len}m",
            closest_candidate=candidates[closest_idx] if closest_idx is not None else None,
            closest_diff_m=closest_diff)
        result.reason = "S1 not confirmed by distance -- cannot proceed to S2/S3/T"
        return result

    s1_cand = candidates[s1_idx]
    result.s1_confirmed = ConfirmedMarker(
        role="S1", candidate=s1_cand, measured_distance_m=arc_lengths_m[s1_idx],
        panel_value_m=s1_len, diff_m=s1_diff, text_label_agrees=_text_label_agrees(s1_cand, "S1"))
    claimed.add(s1_idx)

    forward_from_s1 = [_forward_arc_distance(arc_lengths_m[s1_idx], arc, total_length_m)
                        for arc in arc_lengths_m]
    s2_idx, s2_diff = _best_match(forward_from_s1, s2_len, claimed)
    if s2_idx is None:
        closest_idx, closest_diff = _closest(forward_from_s1, s2_len, claimed)
        result.s2_unresolved = UnresolvedStep(
            step="S2",
            reason=f"no candidate within {TOLERANCE_M}m of sector2_length={s2_len}m "
                   f"(forward distance from the confirmed S1 marker)",
            closest_candidate=candidates[closest_idx] if closest_idx is not None else None,
            closest_diff_m=closest_diff)
        result.reason = "S2 not confirmed by distance -- cannot proceed to S3/T"
        return result

    s2_cand = candidates[s2_idx]
    result.s2_confirmed = ConfirmedMarker(
        role="S2", candidate=s2_cand, measured_distance_m=forward_from_s1[s2_idx],
        panel_value_m=s2_len, diff_m=s2_diff, text_label_agrees=_text_label_agrees(s2_cand, "S2"))
    claimed.add(s2_idx)

    wraparound_m = total_length_m - arc_lengths_m[s2_idx]
    s3_diff = abs(wraparound_m - s3_len)
    result.s3_wraparound_distance_m = wraparound_m
    result.s3_wraparound_diff_m = s3_diff
    result.s3_confirms_control_line = s3_diff <= TOLERANCE_M

    if result.s3_confirms_control_line:
        cl_idx, cl_diff = None, None
        for i, arc in enumerate(arc_lengths_m):
            if i in claimed:
                continue
            diff_to_boundary = min(arc, total_length_m - arc)
            if diff_to_boundary <= TOLERANCE_M and (cl_diff is None or diff_to_boundary < cl_diff):
                cl_idx, cl_diff = i, diff_to_boundary
        if cl_idx is not None:
            cl_cand = candidates[cl_idx]
            result.control_line_marker_confirmed = ConfirmedMarker(
                role="CONTROL LINE", candidate=cl_cand, measured_distance_m=arc_lengths_m[cl_idx],
                panel_value_m=0.0, diff_m=cl_diff,
                text_label_agrees=_text_label_agrees(cl_cand, "CONTROL LINE"))
            claimed.add(cl_idx)
            result.control_line_marker_note = (
                f"S3 wraparound distance ({wraparound_m:.3f}m) matches sector3_length "
                f"({s3_len}m) within {TOLERANCE_M}m (diff={s3_diff:.3f}m); a black candidate "
                f"at arc-length {arc_lengths_m[cl_idx]:.3f}m confirms as the physical "
                f"control-line marker.")
        else:
            result.control_line_marker_note = (
                f"S3 wraparound distance ({wraparound_m:.3f}m) matches sector3_length "
                f"({s3_len}m) within {TOLERANCE_M}m (diff={s3_diff:.3f}m), but no unclaimed "
                f"black candidate sits near arc-length 0/{total_length_m:.3f}m within "
                f"{TOLERANCE_M}m -- no physical control-line marker found on this track "
                f"(a valid, honest outcome, not an error).")
    else:
        result.control_line_marker_note = (
            f"S3 wraparound distance ({wraparound_m:.3f}m) does NOT match sector3_length "
            f"({s3_len}m) within {TOLERANCE_M}m (diff={s3_diff:.3f}m) -- cannot confirm a "
            f"control-line marker via this check.")

    remaining = [i for i in range(len(candidates)) if i not in claimed]
    if len(remaining) == 1:
        t_idx = remaining[0]
        t_cand = candidates[t_idx]
        result.t_confirmed = ConfirmedMarker(
            role="T", candidate=t_cand, measured_distance_m=arc_lengths_m[t_idx],
            panel_value_m=None, diff_m=None, text_label_agrees=_text_label_agrees(t_cand, "T"))
        result.resolved = True
        result.reason = "S1, S2, T all confirmed by distance" + (
            "; control-line marker also confirmed"
            if result.control_line_marker_confirmed is not None else "")
    else:
        result.t_unresolved = UnresolvedStep(
            step="T",
            reason=f"{len(remaining)} candidates remain unaccounted for after S1/S2/"
                   f"control-line-marker assignment (expected exactly 1 for T)")
        result.resolved = False
        result.reason = f"T not confirmed -- {len(remaining)} candidates remain (expected 1)"

    return result
