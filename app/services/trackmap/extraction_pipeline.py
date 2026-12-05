"""Extraction pipeline."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from app import parse_alerts
from app.services.trackmap.centerline_extractor import Triangle, extract_black_triangle_family
from app.services.trackmap.centerline_extractor_v4 import V4Result, extract_v4_from_black_triangles
from app.services.trackmap.checkered_flag_matcher import (
    CONTROL_LINE_LABEL,
    START_LINE_LABEL,
    CheckeredFlagNotFoundError,
    LegendIcon,
    MatchAttempt,
    find_legend_icon_match,
)
from app.services.trackmap.label_classifier import LabelClassificationResult, classify_blue_labels
from app.services.trackmap.marker_distance_confirmation import (
    MarkerConfirmationResult,
    confirm_markers_by_distance,
)
from app.services.trackmap.page_object_extractor import (
    FullPageExtraction,
    _curves_inside_bbox,
    _strings_inside_bbox,
    extract_circuit_data,
    extract_full_circuit_map_page,
    find_circuit_data_panel_bbox,
    find_legend,
)
from app.services.circuit_map_match import is_circuit_map_label
from app.services.trackmap.pdf_cover_extractor import _TITLE_SEPARATOR
from app.services.trackmap.straight_mode_zone_extractor import (
    StraightModeZonesResult,
    extract_straight_mode_zones_geometry,
)
from app.services.trackmap.track_marker_extractor import TrackMarkerResult, extract_track_markers

BBox = tuple[float, float, float, float]


class OneRoleViolation(Exception):
    pass


@dataclass
class UnidentifiedPool:
    strings: dict[int, dict]
    curves: dict[int, dict]
    _claimed_string_ids: set[int] = field(default_factory=set)
    _claimed_curve_ids: set[int] = field(default_factory=set)

    @classmethod
    def build(cls, strings: list[dict], curves: list[dict]) -> "UnidentifiedPool":
        return cls(strings={id(s): s for s in strings}, curves={id(c): c for c in curves})

    @property
    def claimed_string_ids(self) -> set[int]:
        return set(self._claimed_string_ids)

    def claim_strings(self, stage: str, items: list[dict]) -> list[dict]:
        claimed = []
        for s in items:
            key = id(s)
            if key not in self.strings:
                continue
            if key in self._claimed_string_ids:
                raise OneRoleViolation(f"{stage}: string {key!r} claimed twice")
            self._claimed_string_ids.add(key)
            del self.strings[key]
            claimed.append(s)
        return claimed

    def claim_curves(self, stage: str, items: list[dict]) -> list[dict]:
        claimed = []
        for c in items:
            key = id(c)
            if key not in self.curves:
                continue
            if key in self._claimed_curve_ids:
                raise OneRoleViolation(f"{stage}: curve {key!r} claimed twice")
            self._claimed_curve_ids.add(key)
            del self.curves[key]
            claimed.append(c)
        return claimed

    def claim_curves_by_triangle_multiset(self, stage: str, triangles: list[Triangle]
                                           ) -> tuple[list[dict], int]:
        remaining = Counter(triangles)
        claimed = []
        for key, c in list(self.curves.items()):
            if len(c["pts"]) != 3:
                continue
            tri = tuple(c["pts"])
            if remaining.get(tri, 0) > 0:
                remaining[tri] -= 1
                if key in self._claimed_curve_ids:
                    raise OneRoleViolation(f"{stage}: curve {key!r} claimed twice")
                self._claimed_curve_ids.add(key)
                del self.curves[key]
                claimed.append(c)
        unmatched = sum(v for v in remaining.values() if v > 0)
        return claimed, unmatched


@dataclass
class TitleStageResult:
    title_string: dict | None
    subtitle_string: dict | None
    judgment_call_note: str


@dataclass
class CircuitDataStageResult:
    bbox: BBox | None
    fields: dict
    claimed_strings: list[dict]
    claimed_curves: list[dict]


@dataclass
class LegendStageResult:
    anchor: dict | None
    claimed_strings: list[dict]
    claimed_curves: list[dict]


@dataclass
class TrackTriangleStageResult:
    v4: V4Result | None
    raw_triangles: list[Triangle]
    accepted_triangles: list[Triangle]
    claimed_curves: list[dict]
    unmatched_raw_triangles: int
    reattributed_to_legend_icon: list[Triangle]


@dataclass
class IconStageResult:
    label: str
    icon: LegendIcon | None
    match: MatchAttempt | None
    error: str | None
    claimed_curves: list[dict]


@dataclass
class PipelineResult:
    slug: str

    title: TitleStageResult
    circuit_data: CircuitDataStageResult
    legend: LegendStageResult
    track_triangles: TrackTriangleStageResult
    start_line_icon: IconStageResult
    control_line_icon: IconStageResult
    track_markers: TrackMarkerResult | None
    track_markers_error: str | None
    sm_zones: StraightModeZonesResult | None
    labels: LabelClassificationResult | None
    marker_confirmation: MarkerConfirmationResult | None = None
    confirmed_role_overrides: dict[int, str] = field(default_factory=dict)

    still_unidentified_strings: list[dict] = field(default_factory=list)
    still_unidentified_curves: list[dict] = field(default_factory=list)

    stage_counts: dict[str, dict] = field(default_factory=dict)


def _stage2_title_subtitle(pool: UnidentifiedPool, page: FullPageExtraction
                            ) -> TitleStageResult:
    title_string = None
    for s in pool.strings.values():
        m = _TITLE_SEPARATOR.search(s["text"])
        if not m:
            continue
        name = s["text"][: m.start()].strip()
        location = s["text"][m.end():].strip()
        if name == page.circuit_name and location == (page.circuit_location or ""):
            title_string = s
            break

    subtitle_string = None
    for s in pool.strings.values():
        if is_circuit_map_label(s["text"]):
            subtitle_string = s
            break

    to_claim = [s for s in (title_string, subtitle_string) if s is not None]
    pool.claim_strings("title_subtitle", to_claim)

    note = (
        "page.cover_title/cover_subtitle live on a different PAGE (index 0, the PDF's own "
        "cover) than this page's strings/curves pool (index "
        f"{page.page_index}) and are never present in this pool to claim. Interpreted "
        "'title'/'subtitle' as the circuit-map page's OWN first/second line instead "
        "(circuit_name/circuit_location's source string, and the 'Circuit Map' heading) "
        "-- a judgment call, not stated verbatim in the human's instruction."
    )
    return TitleStageResult(title_string=title_string, subtitle_string=subtitle_string,
                             judgment_call_note=note)


def _stage3_circuit_data(pool: UnidentifiedPool, strings_all: list[dict]) -> CircuitDataStageResult:
    bbox = find_circuit_data_panel_bbox(strings_all)
    fields = extract_circuit_data(strings_all)
    if bbox is None:
        return CircuitDataStageResult(bbox=None, fields=fields, claimed_strings=[], claimed_curves=[])

    matched_strings = _strings_inside_bbox(list(pool.strings.values()), list(bbox))
    matched_curves = _curves_inside_bbox(list(pool.curves.values()), list(bbox))
    claimed_strings = pool.claim_strings("circuit_data_panel", matched_strings)
    claimed_curves = pool.claim_curves("circuit_data_panel", matched_curves)
    return CircuitDataStageResult(bbox=bbox, fields=fields, claimed_strings=claimed_strings,
                                   claimed_curves=claimed_curves)


def _stage4_legend(pool: UnidentifiedPool, strings_all: list[dict], curves_all: list[dict]
                    ) -> LegendStageResult:
    anchor, legend_strings, legend_curves = find_legend(strings_all, curves_all)
    if anchor is None:
        return LegendStageResult(anchor=None, claimed_strings=[], claimed_curves=[])

    claimed_strings = pool.claim_strings("legend", [anchor] + legend_strings)
    claimed_curves = pool.claim_curves("legend", legend_curves)
    return LegendStageResult(anchor=anchor, claimed_strings=claimed_strings,
                              claimed_curves=claimed_curves)


def _stage5a_accepted_track(pool: UnidentifiedPool, curves_all: list[dict], slug: str
                             ) -> tuple[V4Result | None, list[Triangle], list[Triangle], list[dict], int]:
    raw = extract_black_triangle_family(curves_all)
    if not raw:
        return None, [], [], [], 0

    v4 = extract_v4_from_black_triangles(raw, slug)
    accepted = v4.even_triangles + v4.odd_triangles
    claimed_curves, unmatched = pool.claim_curves_by_triangle_multiset(
        "track_triangles_accepted", accepted)
    return v4, raw, accepted, claimed_curves, unmatched


def _stage5b_altitude_excluded_track(pool: UnidentifiedPool, raw: list[Triangle],
                                      accepted: list[Triangle], icon_claimed: set[Triangle],
                                      stage: str) -> tuple[list[dict], int, list[Triangle]]:
    accepted_set = set(accepted)
    remainder = [t for t in raw if t not in accepted_set]
    reattributed = [t for t in remainder if t in icon_claimed]
    remainder_track = [t for t in remainder if t not in icon_claimed]
    claimed_curves, unmatched = pool.claim_curves_by_triangle_multiset(stage, remainder_track)
    return claimed_curves, unmatched, reattributed


def _stage6_legend_icon_on_track(pool: UnidentifiedPool, strings_all: list[dict],
                                  curves_all: list[dict], slug: str, label: str,
                                  claimed_triangles: set[Triangle]) -> IconStageResult:
    try:
        icon, match = find_legend_icon_match(strings_all, curves_all, slug, label,
                                              claimed=claimed_triangles)
    except CheckeredFlagNotFoundError as exc:
        return IconStageResult(label=label, icon=None, match=None, error=str(exc),
                                claimed_curves=[])

    claimed_curves, _unmatched = pool.claim_curves_by_triangle_multiset(
        f"legend_icon_on_track:{label}", match.tris)
    return IconStageResult(label=label, icon=icon, match=match, error=None,
                            claimed_curves=claimed_curves)


def _stage7_track_markers(pool: UnidentifiedPool, strings_all: list[dict], curves_all: list[dict],
                           slug: str, claimed_triangles: set[Triangle]
                           ) -> tuple[TrackMarkerResult | None, str | None, list[dict], list[dict]]:
    try:
        result = extract_track_markers(strings_all, curves_all, slug, claimed=claimed_triangles)
    except Exception as exc:
        parse_alerts.report("track_markers", exc, exc_info=True)
        return None, str(exc), [], []

    all_marker_tris = [t for cand in result.black_candidates for t in cand.tris]
    all_marker_tris += [t for cand in result.green_candidates for t in cand.tris]
    claimed_curves, _unmatched = pool.claim_curves_by_triangle_multiset(
        "track_markers", all_marker_tris)
    claimed_strings = pool.claim_strings("track_markers", result.claimed_label_strings)
    return result, None, claimed_curves, claimed_strings


def _stage_confirm_markers_by_distance(strings_all: list[dict], curves_all: list[dict],
                                        slug: str, track_markers: TrackMarkerResult | None
                                        ) -> tuple[MarkerConfirmationResult | None, dict[int, str]]:
    if track_markers is None:
        return None, {}

    confirmation = confirm_markers_by_distance(
        strings_all, curves_all, slug, track_markers.black_candidates)
    if not confirmation.resolved:
        parse_alerts.report("marker_distance_confirmation", confirmation.reason)
    overrides: dict[int, str] = {}
    for confirmed in (confirmation.s1_confirmed, confirmation.s2_confirmed,
                      confirmation.t_confirmed, confirmation.control_line_marker_confirmed):
        if confirmed is None:
            continue
        overrides[id(confirmed.candidate)] = confirmed.role
        confirmed.candidate.identified_role = confirmed.role
    return confirmation, overrides


def _stage8_sm_zones(pool: UnidentifiedPool, strings_all: list[dict], curves_all: list[dict],
                      slug: str) -> tuple[StraightModeZonesResult | None, str | None, list[dict]]:
    try:
        result = extract_straight_mode_zones_geometry(strings_all, curves_all, slug)
    except Exception as exc:
        parse_alerts.report("sm_zones", exc, exc_info=True)
        return None, str(exc), []

    claimed_strings = pool.claim_strings("sm_zones", result.claimed_label_strings)
    return result, None, claimed_strings


def _stage9_10_labels(pool: UnidentifiedPool, strings_all: list[dict], curves_all: list[dict],
                       slug: str, claimed_label_ids: set[int]
                       ) -> tuple[LabelClassificationResult | None, list[dict]]:
    result = classify_blue_labels(strings_all, curves_all, slug, claimed_labels=claimed_label_ids)

    by_bbox: dict[tuple, dict] = {tuple(s["bbox"]): s for s in pool.strings.values()}
    to_claim = []
    for lbl in result.marshal_post_labels + result.marshal_light_labels + result.corner_labels:
        s = by_bbox.get(lbl.bbox)
        if s is not None:
            to_claim.append(s)

    claimed_strings = pool.claim_strings("labels", to_claim)
    return result, claimed_strings


def run_extraction_pipeline(pdf_path: str, slug: str) -> PipelineResult:
    with parse_alerts.about(slug, Path(pdf_path).name):
        return _run_extraction_pipeline(pdf_path, slug)


def _run_extraction_pipeline(pdf_path: str, slug: str) -> PipelineResult:
    page = extract_full_circuit_map_page(pdf_path)
    pool = UnidentifiedPool.build(page.strings, page.curves)

    stage_counts: dict[str, dict] = {}

    title = _stage2_title_subtitle(pool, page)
    stage_counts["2_title_subtitle"] = {
        "claimed_strings": (1 if title.title_string else 0) + (1 if title.subtitle_string else 0),
        "claimed_curves": 0,
    }

    circuit_data = _stage3_circuit_data(pool, page.strings)
    stage_counts["3_circuit_data_panel"] = {
        "claimed_strings": len(circuit_data.claimed_strings),
        "claimed_curves": len(circuit_data.claimed_curves),
    }

    legend = _stage4_legend(pool, page.strings, page.curves)
    stage_counts["4_legend"] = {
        "claimed_strings": len(legend.claimed_strings),
        "claimed_curves": len(legend.claimed_curves),
    }

    v4, raw_tris, accepted_tris, accepted_claimed_curves, accepted_unmatched = \
        _stage5a_accepted_track(pool, page.curves, slug)
    claimed_tris: set[Triangle] = set(accepted_tris)

    start_line_icon = _stage6_legend_icon_on_track(
        pool, page.strings, page.curves, slug, START_LINE_LABEL, claimed_tris)
    icon_claimed_tris: set[Triangle] = set()
    if start_line_icon.match is not None:
        icon_claimed_tris |= set(start_line_icon.match.tris)
    control_line_icon = _stage6_legend_icon_on_track(
        pool, page.strings, page.curves, slug, CONTROL_LINE_LABEL, claimed_tris | icon_claimed_tris)
    if control_line_icon.match is not None:
        icon_claimed_tris |= set(control_line_icon.match.tris)
    stage_counts["6_legend_icons_on_track"] = {
        "claimed_strings": 0,
        "claimed_curves": len(start_line_icon.claimed_curves) + len(control_line_icon.claimed_curves),
        "start_line_found": start_line_icon.match is not None,
        "control_line_found": control_line_icon.match is not None,
    }

    remainder_claimed_curves, remainder_unmatched, reattributed = _stage5b_altitude_excluded_track(
        pool, raw_tris, accepted_tris, icon_claimed_tris, "track_triangles_altitude_excluded")
    track_triangles = TrackTriangleStageResult(
        v4=v4, raw_triangles=raw_tris, accepted_triangles=accepted_tris,
        claimed_curves=accepted_claimed_curves + remainder_claimed_curves,
        unmatched_raw_triangles=accepted_unmatched + remainder_unmatched,
        reattributed_to_legend_icon=reattributed,
    )
    stage_counts["5_track_triangles"] = {
        "claimed_strings": 0,
        "claimed_curves": len(track_triangles.claimed_curves),
        "raw_triangle_count": len(raw_tris),
        "accepted_triangle_count": len(accepted_tris),
        "unmatched_raw_triangles": track_triangles.unmatched_raw_triangles,
        "reattributed_to_legend_icon": len(reattributed),
    }
    claimed_tris |= icon_claimed_tris

    track_markers, track_markers_error, tm_claimed_curves, tm_claimed_strings = _stage7_track_markers(
        pool, page.strings, page.curves, slug, claimed_tris)
    if track_markers is not None:
        claimed_tris |= {t for cand in track_markers.black_candidates for t in cand.tris}
        claimed_tris |= {t for cand in track_markers.green_candidates for t in cand.tris}
    stage_counts["6_7_black_and_OT_markers"] = {
        "claimed_strings": len(tm_claimed_strings),
        "claimed_curves": len(tm_claimed_curves),
        "error": track_markers_error,
    }

    marker_confirmation, confirmed_role_overrides = _stage_confirm_markers_by_distance(
        page.strings, page.curves, slug, track_markers)
    stage_counts["6_7b_marker_distance_confirmation"] = {
        "claimed_strings": 0,
        "claimed_curves": 0,
        "resolved": marker_confirmation.resolved if marker_confirmation is not None else None,
        "reason": marker_confirmation.reason if marker_confirmation is not None else
                  "skipped -- track_markers stage failed upstream",
        "role_overrides": len(confirmed_role_overrides),
    }

    sm_zones, sm_error, sm_claimed_strings = _stage8_sm_zones(pool, page.strings, page.curves, slug)
    stage_counts["8_sm_zones"] = {
        "claimed_strings": len(sm_claimed_strings),
        "claimed_curves": 0,
        "error": sm_error,
    }

    labels, label_claimed_strings = _stage9_10_labels(
        pool, page.strings, page.curves, slug, pool.claimed_string_ids)
    stage_counts["9_10_marshal_and_corner_labels"] = {
        "claimed_strings": len(label_claimed_strings),
        "claimed_curves": 0,
    }

    still_unidentified_strings = list(pool.strings.values())
    still_unidentified_curves = list(pool.curves.values())
    stage_counts["11_still_unidentified"] = {
        "strings": len(still_unidentified_strings),
        "curves": len(still_unidentified_curves),
    }

    return PipelineResult(
        slug=slug,
        title=title,
        circuit_data=circuit_data,
        legend=legend,
        track_triangles=track_triangles,
        start_line_icon=start_line_icon,
        control_line_icon=control_line_icon,
        track_markers=track_markers,
        track_markers_error=track_markers_error,
        sm_zones=sm_zones,
        labels=labels,
        marker_confirmation=marker_confirmation,
        confirmed_role_overrides=confirmed_role_overrides,
        still_unidentified_strings=still_unidentified_strings,
        still_unidentified_curves=still_unidentified_curves,
        stage_counts=stage_counts,
    )
