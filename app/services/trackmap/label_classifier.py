"""Label classifier."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.trackmap.checkered_flag_matcher import _colours_match, _legend_exclusion_bbox
from app.services.trackmap.legend_style_extractor import _by_label, nearest_example_token
from app.services.trackmap.page_object_extractor import find_circuit_data_panel_bbox, find_legend

BBox = tuple[float, float, float, float]
Point = tuple[float, float]

COLOUR_MATCH_TOL = 0.02

SIZE_CLUSTER_TOL_PT = 0.05


def _outside_bbox(bbox: BBox, exclude: BBox | None) -> bool:
    if exclude is None:
        return True
    bx0, by0, bx1, by1 = exclude
    x0, y0, x1, y1 = bbox
    return x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1


def _label_centroid(s: dict) -> Point:
    x0, y0, x1, y1 = s["bbox"]
    return ((x0 + x1) / 2, (y0 + y1) / 2)


@dataclass
class LabelInfo:
    text: str
    bbox: BBox
    centroid: Point
    colour: object
    font: str
    size: float


def _to_label_info(s: dict) -> LabelInfo:
    return LabelInfo(
        text=s["text"].strip(),
        bbox=tuple(s["bbox"]),
        centroid=_label_centroid(s),
        colour=s.get("color"),
        font=s.get("font"),
        size=s["size_range"][1],
    )


@dataclass
class SizeStats:
    n: int
    min_size: float | None
    max_size: float | None
    mean_size: float | None


def _size_stats(labels: list[LabelInfo]) -> SizeStats:
    if not labels:
        return SizeStats(n=0, min_size=None, max_size=None, mean_size=None)
    sizes = [lbl.size for lbl in labels]
    return SizeStats(n=len(sizes), min_size=min(sizes), max_size=max(sizes),
                      mean_size=sum(sizes) / len(sizes))


@dataclass
class LabelClassificationResult:
    slug: str

    marshal_post_signature_colour: object | None
    marshal_post_signature_font: str | None
    marshal_post_labels: list[LabelInfo] = field(default_factory=list)
    marshal_post_signature_size: float | None = None
    marshal_post_legend_text_size: float | None = None
    marshal_post_size_ratio_to_legend: float | None = None

    marshal_light_signature_colour: object | None = None
    marshal_light_signature_source: str | None = None
    marshal_light_labels: list[LabelInfo] = field(default_factory=list)
    marshal_light_signature_font: str | None = None
    marshal_light_signature_size: float | None = None
    marshal_light_legend_text_size: float | None = None
    marshal_light_size_ratio_to_legend: float | None = None

    corner_label_legend_colour: object | None = None
    corner_labels: list[LabelInfo] = field(default_factory=list)
    corner_legend_text_size: float | None = None
    corner_size_ratio_to_legend: float | None = None

    marshal_post_size_stats: SizeStats = field(default_factory=lambda: SizeStats(0, None, None, None))
    marshal_light_size_stats: SizeStats = field(default_factory=lambda: SizeStats(0, None, None, None))
    corner_size_stats: SizeStats = field(default_factory=lambda: SizeStats(0, None, None, None))

    notes: list[str] = field(default_factory=list)


def _resolve_marshal_post_signature(legend_strings: list[dict]) -> tuple[object | None, str | None]:
    lbl = _by_label(legend_strings, "MARSHAL POST")
    if lbl is None:
        return None, None
    return lbl.get("color"), lbl.get("font")


def _resolve_marshal_light_colour(legend_strings: list[dict]
                                   ) -> tuple[object | None, str | None, float | None]:
    lbl = _by_label(legend_strings, "FIA LIGHT PANEL")
    if lbl is None:
        return None, None, None
    example = nearest_example_token(legend_strings, lbl)
    if example is not None and example.get("color") is not None:
        return (example["color"],
                f"legend example token {example['text']!r} adjacent to 'FIA LIGHT PANEL'",
                example["size_range"][1])
    if lbl.get("color") is not None:
        return lbl["color"], "legend heading text 'FIA LIGHT PANEL' itself", lbl["size_range"][1]
    return None, None, None


def _dominant_font_size_cluster(candidates: list[dict]
                                 ) -> tuple[tuple[str | None, float] | None, list[dict], list[str]]:
    if not candidates:
        return None, [], []

    clusters: list[list] = []
    for s in candidates:
        font = s.get("font")
        size = s["size_range"][1]
        for cl in clusters:
            if cl[0] == font and abs(cl[1] - size) <= SIZE_CLUSTER_TOL_PT:
                cl[2].append(s)
                break
        else:
            clusters.append([font, size, [s]])

    clusters.sort(key=lambda cl: -len(cl[2]))
    notes: list[str] = []
    if len(clusters) > 1:
        notes.append(
            f"{len(clusters)} distinct (font, size) cluster(s) found among "
            f"{len(candidates)} colour-matched candidate(s) -- using the dominant one "
            f"(font={clusters[0][0]!r}, size={clusters[0][1]}, "
            f"{len(clusters[0][2])} member(s)); other cluster(s): "
            f"{[(cl[0], cl[1], len(cl[2])) for cl in clusters[1:]]}")

    font, size, members = clusters[0]
    return (font, size), members, notes


def classify_blue_labels(strings: list[dict], curves: list[dict], slug: str,
                          claimed_labels: set[int] | None = None
                          ) -> LabelClassificationResult:
    notes: list[str] = []
    anchor, legend_strings, _legend_curves = find_legend(strings, curves)
    if anchor is None:
        notes.append("legend not found on page -- cannot resolve any of the three "
                      "label-family signatures; every result below is empty.")
        return LabelClassificationResult(
            slug=slug, marshal_post_signature_colour=None, marshal_post_signature_font=None,
            notes=notes)

    legend_bbox = _legend_exclusion_bbox(strings, curves)
    panel_bbox = find_circuit_data_panel_bbox(strings)

    mp_lbl = _by_label(legend_strings, "MARSHAL POST")
    mp_legend_size = mp_lbl["size_range"][1] if mp_lbl is not None else None
    mp_colour, mp_font = _resolve_marshal_post_signature(legend_strings)
    if mp_colour is None:
        notes.append("'MARSHAL POST' legend entry not found -- marshal-post exclusion "
                      "cannot be performed; its labels (if any) will fall through to "
                      "'corner_labels' unfiltered.")

    fl_colour, fl_source, fl_legend_size = _resolve_marshal_light_colour(legend_strings)
    if fl_colour is None:
        notes.append("'FIA LIGHT PANEL' legend entry (heading or example token) not found "
                      "-- marshal-light identification cannot be performed.")

    corner_legend_colour = None
    corner_legend_size = None
    corner_lbl = _by_label(legend_strings, "CORNER NUMBER")
    if corner_lbl is not None:
        corner_legend_colour = corner_lbl.get("color")
        corner_legend_size = corner_lbl["size_range"][1]
        if corner_legend_colour is None:
            notes.append("'CORNER NUMBER' legend entry found but carries no colour -- "
                          "matches the phase-spec's own 'legend sometimes lacks a labelled "
                          "blue swatch' case; corner labels below are identified purely by "
                          "exclusion, with no cross-check available.")
    else:
        notes.append("'CORNER NUMBER' legend entry not found at all -- corner labels below "
                      "are identified purely by exclusion, with no cross-check available.")

    claimed = claimed_labels or set()
    candidates = [
        s for s in strings
        if _outside_bbox(s["bbox"], legend_bbox)
        and _outside_bbox(s["bbox"], panel_bbox)
        and s.get("color") is not None
        and id(s) not in claimed
    ]

    mp_colour_font_matched = [
        s for s in candidates
        if mp_colour is not None
        and _colours_match(s["color"], mp_colour, COLOUR_MATCH_TOL)
        and s.get("font") == mp_font
    ]
    mp_signature, marshal_post_raw, mp_cluster_notes = _dominant_font_size_cluster(
        mp_colour_font_matched)
    notes += [f"marshal-post: {n}" for n in mp_cluster_notes]
    mp_size = mp_signature[1] if mp_signature else None
    marshal_post_ids = {id(s) for s in marshal_post_raw}
    remaining = [s for s in candidates if id(s) not in marshal_post_ids]

    fl_colour_matched = [
        s for s in remaining
        if fl_colour is not None and _colours_match(s["color"], fl_colour, COLOUR_MATCH_TOL)
    ]
    fl_signature, marshal_light_raw, fl_cluster_notes = _dominant_font_size_cluster(
        fl_colour_matched)
    notes += [f"marshal-lights: {n}" for n in fl_cluster_notes]
    fl_font = fl_signature[0] if fl_signature else None
    fl_size = fl_signature[1] if fl_signature else None
    marshal_light_ids = {id(s) for s in marshal_light_raw}
    remaining2 = [s for s in remaining if id(s) not in marshal_light_ids]

    corner_raw = remaining2

    if corner_legend_colour is not None and corner_raw:
        mismatched = [s for s in corner_raw
                      if not _colours_match(s["color"], corner_legend_colour, COLOUR_MATCH_TOL)]
        if mismatched:
            notes.append(
                f"{len(mismatched)} of {len(corner_raw)} exclusion-derived corner-label "
                f"candidate(s) do NOT match the legend's own 'CORNER NUMBER' colour "
                f"({corner_legend_colour!r}) -- reporting all of them anyway (exclusion is "
                f"the identification method, this is only a cross-check), sample "
                f"mismatched colours: {[m['color'] for m in mismatched[:5]]}")

    marshal_post_labels = [_to_label_info(s) for s in marshal_post_raw]
    marshal_light_labels = [_to_label_info(s) for s in marshal_light_raw]
    corner_labels = [_to_label_info(s) for s in corner_raw]

    if not marshal_light_labels:
        notes.append("zero marshal-lights-panel labels identified.")
    if not corner_labels:
        notes.append("zero corner labels identified.")

    mp_ratio = (mp_size / mp_legend_size) if (mp_size is not None and mp_legend_size) else None
    fl_ratio = (fl_size / fl_legend_size) if (fl_size is not None and fl_legend_size) else None
    corner_page_size = corner_labels[0].size if corner_labels else None
    corner_ratio = ((corner_page_size / corner_legend_size)
                     if (corner_page_size is not None and corner_legend_size) else None)

    return LabelClassificationResult(
        slug=slug,
        marshal_post_signature_colour=mp_colour,
        marshal_post_signature_font=mp_font,
        marshal_post_labels=marshal_post_labels,
        marshal_post_signature_size=mp_size,
        marshal_post_legend_text_size=mp_legend_size,
        marshal_post_size_ratio_to_legend=mp_ratio,
        marshal_light_signature_colour=fl_colour,
        marshal_light_signature_source=fl_source,
        marshal_light_labels=marshal_light_labels,
        marshal_light_signature_font=fl_font,
        marshal_light_signature_size=fl_size,
        marshal_light_legend_text_size=fl_legend_size,
        marshal_light_size_ratio_to_legend=fl_ratio,
        corner_label_legend_colour=corner_legend_colour,
        corner_labels=corner_labels,
        corner_legend_text_size=corner_legend_size,
        corner_size_ratio_to_legend=corner_ratio,
        marshal_post_size_stats=_size_stats(marshal_post_labels),
        marshal_light_size_stats=_size_stats(marshal_light_labels),
        corner_size_stats=_size_stats(corner_labels),
        notes=notes,
    )
