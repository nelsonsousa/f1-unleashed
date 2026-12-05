"""Extract legend."""

from __future__ import annotations

from app.services.trackmap_pure.colour_ranges import (
    PANEL_RED_COLOUR_RANGE,
    colour_in_range,
)

LEGEND_HEADING = "legend"

PANEL_RED_DEFAULT = (1.0, 0.0, 0.0)
_BORDER_STROKE_COLOUR = (1.0, 0.0, 0.0)
_BORDER_COLOUR_TOL = 0.02
_BORDER_CORNER_MIN_SIZE = 2.5
_BORDER_CORNER_MAX_SIZE = 10.0
_BORDER_CORNER_COUNT = 4
_BORDER_EDGE_TOL = 0.1
_BORDER_EDGE_MIN_LENGTH = 10.0

_TOP_SECTION_LABELS = (
    "start line",
    "control line",
    "corner number",
    "fia light panel",
    "marshal post",
)


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _text(obj: dict) -> str:
    return obj["text"].strip().lower()


def _font_weight(font: str | None) -> str:
    return "bold" if font and "bold" in font.lower() else "regular"


def _token_style(token: dict | None) -> dict:
    if token is None:
        return {"text": None, "font": None, "fontWeight": None, "colour": None}
    return {
        "text": token["text"].strip(),
        "font": token["font"],
        "fontWeight": _font_weight(token["font"]),
        "colour": token["color"],
    }


def _is_border_red(colour) -> bool:
    if not isinstance(colour, (tuple, list)) or len(colour) != 3:
        return False
    return all(abs(c - r) <= _BORDER_COLOUR_TOL for c, r in zip(colour, _BORDER_STROKE_COLOUR))


def _is_border_corner(obj: dict) -> bool:
    if _is_string_object(obj) or obj["type"] != "LTCurve" or not obj["stroke"] or obj["fill"]:
        return False
    if len(obj["pts"]) != 4:
        return False
    if not _is_border_red(obj.get("colour")):
        return False
    w = obj["bbox"][2] - obj["bbox"][0]
    h = obj["bbox"][3] - obj["bbox"][1]
    size_ok = _BORDER_CORNER_MIN_SIZE <= w <= _BORDER_CORNER_MAX_SIZE
    return size_ok and _BORDER_CORNER_MIN_SIZE <= h <= _BORDER_CORNER_MAX_SIZE


def _find_border_corners(elements: list[dict]) -> list[dict]:
    corners = [obj for obj in elements if _is_border_corner(obj)]
    if len(corners) != _BORDER_CORNER_COUNT:
        raise ValueError(
            f"extractLegend: expected exactly {_BORDER_CORNER_COUNT} red rounded-corner "
            f"curves marking the legend border, found {len(corners)}"
        )
    return corners


def _is_border_edge(obj: dict, border_bbox: list[float]) -> bool:
    if _is_string_object(obj) or not obj["stroke"] or obj["fill"]:
        return False
    if len(obj["pts"]) != 2:
        return False
    if not _is_border_red(obj.get("colour")):
        return False

    x0, y0, x1, y1 = obj["bbox"]
    bx0, by0, bx1, by1 = border_bbox
    on_left = abs(x0 - bx0) <= _BORDER_EDGE_TOL and abs(x1 - bx0) <= _BORDER_EDGE_TOL
    on_right = abs(x0 - bx1) <= _BORDER_EDGE_TOL and abs(x1 - bx1) <= _BORDER_EDGE_TOL
    on_bottom = abs(y0 - by0) <= _BORDER_EDGE_TOL and abs(y1 - by0) <= _BORDER_EDGE_TOL
    on_top = abs(y0 - by1) <= _BORDER_EDGE_TOL and abs(y1 - by1) <= _BORDER_EDGE_TOL
    length = max(x1 - x0, y1 - y0)
    return (on_left or on_right or on_bottom or on_top) and length >= _BORDER_EDGE_MIN_LENGTH


def _find_border_edges(elements: list[dict], border_bbox: list[float]) -> list[dict]:
    edges = [obj for obj in elements if _is_border_edge(obj, border_bbox)]
    if len(edges) < 4:
        raise ValueError(
            "extractLegend: expected at least 4 red straight-line segments forming the "
            f"legend border's sides (top may be split into two by the heading), found "
            f"{len(edges)}"
        )
    return edges


def _bbox_union(objs: list[dict]) -> list[float]:
    return [
        min(o["bbox"][0] for o in objs),
        min(o["bbox"][1] for o in objs),
        max(o["bbox"][2] for o in objs),
        max(o["bbox"][3] for o in objs),
    ]


def _inside(bbox: list[float], container: list[float]) -> bool:
    return (container[0] <= bbox[0] and bbox[2] <= container[2]
            and container[1] <= bbox[1] and bbox[3] <= container[3])


_ROW_GROWTH_STEP = 1.0


def _overlaps_y_range(bbox: list[float], y0: float, y1: float) -> bool:
    return bbox[1] <= y1 and bbox[3] >= y0


def _bboxes_overlap(a: list[float], b: list[float]) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _extend_bbox(bbox: list[float], amount: float) -> list[float]:
    return [bbox[0] - amount, bbox[1] - amount, bbox[2] + amount, bbox[3] + amount]


def _row_mates(label: dict, pool: list[dict]) -> list[dict]:
    label_y0, label_y1 = label["bbox"][1], label["bbox"][3]
    group = [
        obj for obj in pool
        if obj is not label and _overlaps_y_range(obj["bbox"], label_y0, label_y1)
    ]
    group_ids = {id(obj) for obj in group}

    while True:
        union = _bbox_union(group + [label])
        extended = _extend_bbox(union, _ROW_GROWTH_STEP)
        new_members = [
            obj for obj in pool
            if obj is not label and id(obj) not in group_ids and _bboxes_overlap(extended, obj["bbox"])
        ]
        if not new_members:
            break
        group.extend(new_members)
        group_ids.update(id(obj) for obj in new_members)

    return group


def _icon_from_curves(curves_in_row: list[dict]) -> dict | None:
    if not curves_in_row:
        return None
    colours = sorted({c["colour"] for c in curves_in_row if c.get("colour") is not None}, key=repr)
    return {
        "bbox": _bbox_union(curves_in_row),
        "objects": curves_in_row,
        "colour": colours if len(colours) != 1 else colours[0],
    }


def _find_by_label(pool: list[dict], label_text: str) -> dict | None:
    return next((o for o in pool if _is_string_object(o) and _text(o) == label_text), None)


def _nearest_below(target: dict, pool: list[dict]) -> dict | None:
    candidates = [o for o in pool if o is not target and o["bbox"][1] < target["bbox"][1]]
    if not candidates:
        return None
    return max(candidates, key=lambda o: o["bbox"][1])


def _nearest_above(target: dict, pool: list[dict]) -> dict | None:
    candidates = [o for o in pool if o is not target and o["bbox"][1] > target["bbox"][1]]
    if not candidates:
        return None
    return min(candidates, key=lambda o: o["bbox"][1])


def _extract_top_section(strings_and_curves: list[dict]) -> dict:
    result: dict = {}

    for label_text in ("start line", "control line"):
        label = _find_by_label(strings_and_curves, label_text)
        if label is None:
            raise ValueError(f"extractLegend: legend label {label_text!r} not found")
        mates = _row_mates(label, strings_and_curves)
        curve_mates = [m for m in mates if not _is_string_object(m)]
        text_mates = [m for m in mates if _is_string_object(m)]
        if text_mates:
            raise ValueError(
                f"extractLegend: {label_text!r} row unexpectedly contains string "
                f"content {[t['text'] for t in text_mates]!r} in addition to icon curves"
            )
        icon = _icon_from_curves(curve_mates)
        if icon is None:
            raise ValueError(f"extractLegend: {label_text!r} row has no icon geometry")
        key = "startLine" if label_text == "start line" else "controlLine"
        result[key] = icon

    corner_label = _find_by_label(strings_and_curves, "corner number")
    if corner_label is None:
        raise ValueError("extractLegend: legend label 'corner number' not found")
    corner_mates = [m for m in _row_mates(corner_label, strings_and_curves) if _is_string_object(m)]
    if len(corner_mates) > 1:
        raise ValueError(
            f"extractLegend: 'corner number' row has {len(corner_mates)} example strings, expected 0 or 1"
        )
    result["cornerLabel"] = _token_style(corner_mates[0] if corner_mates else None)

    marshal_label = _find_by_label(strings_and_curves, "marshal post")
    if marshal_label is None:
        raise ValueError("extractLegend: legend label 'marshal post' not found")
    marshal_mates = [m for m in _row_mates(marshal_label, strings_and_curves) if _is_string_object(m)]
    if len(marshal_mates) != 1:
        raise ValueError(
            f"extractLegend: 'marshal post' row has {len(marshal_mates)} example strings, expected exactly 1"
        )
    result["marshallPost"] = _token_style(marshal_mates[0])

    fia_label = _find_by_label(strings_and_curves, "fia light panel")
    if fia_label is None:
        raise ValueError("extractLegend: legend label 'fia light panel' not found")
    fia_mates = _row_mates(fia_label, strings_and_curves)
    fia_rects = [m for m in fia_mates if not _is_string_object(m) and m["type"] == "LTRect"]
    fia_digit_mates = [m for m in fia_mates if _is_string_object(m)]
    if len(fia_rects) > 1:
        raise ValueError(
            f"extractLegend: 'fia light panel' row has {len(fia_rects)} rect icons, expected 0 or 1"
        )
    if len(fia_digit_mates) > 1:
        raise ValueError(
            f"extractLegend: 'fia light panel' row has {len(fia_digit_mates)} example-digit "
            "strings, expected 0 or 1"
        )
    result["marshallPanelIcon"] = (
        _icon_from_curves(fia_rects) if fia_rects
        else {"bbox": None, "objects": [], "colour": PANEL_RED_DEFAULT}
    )
    label_style = _token_style(fia_digit_mates[0] if fia_digit_mates else None)
    if not colour_in_range(label_style["colour"], PANEL_RED_COLOUR_RANGE):
        label_style["colour"] = PANEL_RED_DEFAULT
    result["marshallPanelLabel"] = label_style
    return result


def _extract_straight_mode(strings: list[dict]) -> dict:
    occurrences = [s for s in strings if _text(s) == "straight mode"]
    if len(occurrences) != 2:
        raise ValueError(
            f"extractLegend: expected exactly 2 'STRAIGHT MODE' occurrences, found {len(occurrences)}"
        )

    result = {"normalGrip": None, "lowGrip": None}
    for occurrence in occurrences:
        below = _nearest_below(occurrence, strings)
        above = _nearest_above(occurrence, strings)
        if below is None:
            raise ValueError("extractLegend: no string found below a 'STRAIGHT MODE' occurrence")
        if above is None:
            raise ValueError("extractLegend: no sample-line string found above a 'STRAIGHT MODE' occurrence")

        below_text = _text(below)
        if "normal" in below_text and "grip" in below_text:
            grip_key = "normalGrip"
        elif "low" in below_text and "grip" in below_text:
            grip_key = "lowGrip"
        else:
            raise ValueError(
                f"extractLegend: string below 'STRAIGHT MODE' is {below['text']!r}, "
                "expected a normal/low grip activation label"
            )

        if result[grip_key] is not None:
            raise ValueError(f"extractLegend: both STRAIGHT MODE occurrences resolved to {grip_key!r}")
        result[grip_key] = _token_style(above)

    return result


def _extract_overtake(strings: list[dict]) -> dict:
    result = {"detection": None, "activation": None}
    for token_text, expect in (("ot d", "detection"), ("ot a", "activation")):
        token = next((s for s in strings if _text(s).replace(" ", "") == token_text.replace(" ", "")), None)
        if token is None:
            raise ValueError(f"extractLegend: overtake token {token_text!r} not found")
        below = _nearest_below(token, strings)
        if below is None:
            raise ValueError(f"extractLegend: no string found below overtake token {token_text!r}")
        below_text = _text(below)
        expected_below = "overtake detection" if expect == "detection" else "overtake activation"
        if expected_below not in below_text:
            raise ValueError(
                f"extractLegend: string below {token_text!r} is {below['text']!r}, "
                f"expected to contain {expected_below!r}"
            )
        result[expect] = _token_style(token)
    return result


def extract_legend(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    heading = next((o for o in elements if _is_string_object(o) and _text(o) == LEGEND_HEADING), None)
    if heading is None:
        raise ValueError("extractLegend: no 'LEGEND' heading string found")

    corners = _find_border_corners(elements)
    border_bbox = _bbox_union(corners)
    edges = _find_border_edges(elements, border_bbox)
    border_ids = {id(o) for o in corners} | {id(o) for o in edges}

    inside = [
        obj for obj in elements
        if id(obj) not in border_ids and obj is not heading and _inside(obj["bbox"], border_bbox)
    ]
    inside_strings = [obj for obj in inside if _is_string_object(obj)]

    legend: dict = _extract_top_section(inside)
    legend["straightMode"] = _extract_straight_mode(inside_strings)
    legend["overtakeMode"] = _extract_overtake(inside_strings)

    removed_ids = border_ids | {id(heading)} | {id(obj) for obj in inside}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    new_track_object = {**track_object, "legend": legend}

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
