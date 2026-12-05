"""Extract corner labels."""

from __future__ import annotations

import re

from app.services.trackmap.checkered_flag_matcher import _colours_match, COLOUR_MATCH_TOL
from app.services.trackmap.straight_mode_zone_extractor import (
    Point,
    _cumulative_arc_lengths,
    _project_to_centerline,
)
from app.services.trackmap_pure.colour_ranges import CORNER_LABEL_COLOUR_RANGE, colour_in_range
from app.services.trackmap_pure.extract_marshall_sectors import (
    _centerline_points,
    _resnap_non_monotonic,
    _total_arc_length,
)

_MARSHAL_POST_TEXT_PATTERN = re.compile(r"^M\d+(\.\d+)?[A-Za-z]?$")
_CORNER_LABEL_TEXT_PATTERN = re.compile(r"^\d+[A-Z]?$")


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _is_grayscale(colour: object) -> bool:
    return isinstance(colour, (int, float))


def _bbox_centroid(bbox: list[float]) -> tuple[float, float]:
    return ((bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0)


def _group_by_exact_colour(strings: list[dict]) -> dict[object, list[dict]]:
    groups: dict[object, list[dict]] = {}
    for obj in strings:
        colour = obj.get("color")
        groups.setdefault(colour, []).append(obj)
    return groups


def _is_post_text(obj: dict) -> bool:
    return bool(_MARSHAL_POST_TEXT_PATTERN.match(obj["text"].strip()))


def _select_marshal_post_colour(rgb_groups: dict[object, list[dict]],
                                 legend_colour: object) -> object | None:
    matched = [
        colour for colour in rgb_groups
        if _colours_match(colour, legend_colour, COLOUR_MATCH_TOL)
    ]
    if len(matched) > 1:
        raise ValueError(
            "extractCornerLabels: more than one remaining colour group matches "
            f"legend.marshallPost.colour {legend_colour!r} within tolerance -- cannot "
            "disambiguate the marshal-post group"
        )
    return matched[0] if matched else None


def _is_usable_legend_colour(colour: object) -> bool:
    return isinstance(colour, (tuple, list)) and len(colour) == 3 and tuple(colour) != (0, 0, 0)


def _largest_group(groups: dict[object, list[dict]]) -> object:
    return max(groups, key=lambda colour: len(groups[colour]))


def _select_corner_label_group(rgb_groups: dict[object, list[dict]],
                               legend_colour: object) -> list[dict]:
    if not rgb_groups:
        raise ValueError(
            "extractCornerLabels: no colour groups remain after removing the marshal-post "
            "group -- expected at least one corner-label group"
        )
    if _is_usable_legend_colour(legend_colour):
        matched = {c: g for c, g in rgb_groups.items()
                   if _colours_match(c, legend_colour, COLOUR_MATCH_TOL)}
        pool = matched or rgb_groups
        return pool[_largest_group(pool)]
    in_range = {}
    for colour, group in rgb_groups.items():
        candidates = [o for o in group if _CORNER_LABEL_TEXT_PATTERN.match(o["text"].strip())]
        if candidates and colour_in_range(colour, CORNER_LABEL_COLOUR_RANGE):
            in_range[colour] = candidates
    if not in_range:
        raise ValueError(
            "extractCornerLabels: legend corner colour is not usable and no string group "
            "falls in the default corner-label colour range"
        )
    return in_range[_largest_group(in_range)]


def _resnap_warning(correction: dict) -> str:
    """Resnap warning."""
    frm, to = correction["fromPosition"], correction["toPosition"]
    return (
        f"corner label {correction['number']}: arc-length position non-monotonic "
        f"relative to neighbouring corner labels {correction['previousNumber']} and "
        f"{correction['followingNumber']} -- corrected from "
        f"({frm['x']:.2f}, {frm['y']:.2f}) [arc {correction['fromArcLength']:.2f}pt] to "
        f"({to['x']:.2f}, {to['y']:.2f}) [arc {correction['toArcLength']:.2f}pt], "
        f"re-projected onto the centreline between those two labels "
        f"(arc window {correction['arcWindow']['from']:.2f}-"
        f"{correction['arcWindow']['to']:.2f}pt)"
    )


def extract_corner_labels(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    legend = track_object.get("legend")
    if not legend or "marshallPost" not in legend:
        raise ValueError(
            "extractCornerLabels: trackObject.legend.marshallPost missing -- extract_legend "
            "must run before extract_corner_labels"
        )
    legend_marshal_post_colour = legend["marshallPost"]["colour"]

    centerline = track_object.get("centerline")
    if not centerline:
        raise ValueError(
            "extractCornerLabels: trackObject.centerline missing -- extract_centerline "
            "must run before extract_corner_labels"
        )

    strings = [obj for obj in elements if _is_string_object(obj)]
    all_groups = _group_by_exact_colour(strings)
    rgb_groups = {c: g for c, g in all_groups.items() if not _is_grayscale(c)}

    if not rgb_groups:
        raise ValueError(
            "extractCornerLabels: no non-grayscale string colour groups found -- expected "
            "at least a marshal-post group and a corner-label group"
        )

    pattern_posts = [obj for group in rgb_groups.values() for obj in group if _is_post_text(obj)]
    post_ids = {id(obj) for obj in pattern_posts}
    rgb_groups = {c: [o for o in g if id(o) not in post_ids] for c, g in rgb_groups.items()}
    rgb_groups = {c: g for c, g in rgb_groups.items() if g}

    marshal_post_colour = _select_marshal_post_colour(rgb_groups, legend_marshal_post_colour)
    marshal_post_group = pattern_posts + (
        rgb_groups.pop(marshal_post_colour) if marshal_post_colour is not None else []
    )

    legend_corner_colour = (legend.get("cornerLabel") or {}).get("colour")
    corner_label_group = _select_corner_label_group(rgb_groups, legend_corner_colour)

    centerline_points = _centerline_points(centerline)
    cum = _cumulative_arc_lengths(centerline_points)
    total = _total_arc_length(centerline_points, cum)

    labels: list[dict] = []
    for obj in corner_label_group:
        raw_position = _bbox_centroid(obj["bbox"])
        projection = _project_to_centerline(centerline_points, cum, raw_position)
        labels.append({
            "number": obj["text"].strip(),
            "position": {"x": projection.point[0], "y": projection.point[1]},
            "rawPosition": {"x": raw_position[0], "y": raw_position[1]},
            "_arcLength": projection.arc_length,
        })

    resnapped = _resnap_non_monotonic(labels, centerline_points, cum, total)

    labels.sort(key=lambda label: label["_arcLength"])
    corner_labels = [
        {"text": label["number"], "position": label["position"], "rawPosition": label["rawPosition"]}
        for label in labels
    ]

    removed_ids = {id(obj) for obj in marshal_post_group} | {id(obj) for obj in corner_label_group}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    new_track_object = {**track_object, "cornerLabels": corner_labels}
    if resnapped:
        new_track_object["cornerLabelWarnings"] = [_resnap_warning(c) for c in resnapped]

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
