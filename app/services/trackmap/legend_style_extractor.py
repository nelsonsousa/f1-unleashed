"""Legend style extractor."""

from __future__ import annotations

import re

COLOUR_MATCH_TOL = 0.01

ICON_ROW_PAD_BELOW = 1.0
ICON_ROW_PAD_ABOVE = 7.0

CIRCUIT_DATA_HEADER_Y_MAX = 150.0


def _by_label(legend_strings: list[dict], label: str) -> dict | None:
    return next((s for s in legend_strings if s["text"].strip().upper() == label), None)


def nearest_example_token(legend_strings: list[dict], label_string: dict | None,
                           max_dy: float = 3.0) -> dict | None:
    if label_string is None:
        return None
    same_row = [s for s in legend_strings if s is not label_string
                and abs(s["y0"] - label_string["y0"]) <= max_dy]
    return same_row[0] if same_row else None


def rect_overlapping(curves: list[dict], target_bbox: list[float], pad: float = 3.0) -> dict | None:
    tb = target_bbox
    for c in curves:
        if c["type"] != "LTRect":
            continue
        cb = c["bbox"]
        if not (cb[2] < tb[0] - pad or cb[0] > tb[2] + pad
                or cb[3] < tb[1] - pad or cb[1] > tb[3] + pad):
            return c
    return None


def _row_band(label: dict | None) -> tuple[float, float] | None:
    if label is None:
        return None
    y0 = label["bbox"][1]
    return (y0 - ICON_ROW_PAD_BELOW, y0 + ICON_ROW_PAD_ABOVE)


def _curves_in_band(curves: list[dict], band: tuple[float, float] | None) -> list[dict]:
    if band is None:
        return []
    return [c for c in curves if band[0] <= c["bbox"][1] and c["bbox"][3] <= band[1]]


def _icon_summary(curves_in_row: list[dict]) -> dict | None:
    if not curves_in_row:
        return None
    x0 = min(c["bbox"][0] for c in curves_in_row)
    y0 = min(c["bbox"][1] for c in curves_in_row)
    x1 = max(c["bbox"][2] for c in curves_in_row)
    y1 = max(c["bbox"][3] for c in curves_in_row)
    return {
        "bbox": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
        "n_primitives": len(curves_in_row),
        "primitives": [
            {
                "type": c["type"],
                "bbox": c["bbox"],
                "pts": c["pts"],
                "fill": c["fill"],
                "stroke": c["stroke"],
                "fill_colour": c["non_stroking_color"],
                "stroke_colour": c["stroking_color"],
            }
            for c in curves_in_row
        ],
        "rotation_deg": None,
    }


def _token_style(token: dict | None) -> dict:
    if token is None:
        return {"text": None, "colour": None, "font": None, "size": None}
    return {
        "text": token["text"].strip(),
        "colour": token["color"],
        "font": token["font"],
        "size": token["size_range"][1],
    }


def detect_legend_orientation(legend_strings: list[dict], legend_curves: list[dict]) -> dict:
    votes = {"icon_left_of_label": 0, "icon_right_of_label": 0}
    for label_text in ("START LINE", "CONTROL LINE", "FIA LIGHT PANEL"):
        label = _by_label(legend_strings, label_text)
        if label is None:
            continue
        row_curves = _curves_in_band(legend_curves, _row_band(label))
        if not row_curves:
            continue
        icon_x_mid = (min(c["bbox"][0] for c in row_curves) + max(c["bbox"][2] for c in row_curves)) / 2
        label_x0, label_x1 = label["bbox"][0], label["bbox"][2]
        if icon_x_mid < label_x0:
            votes["icon_left_of_label"] += 1
        elif icon_x_mid > label_x1:
            votes["icon_right_of_label"] += 1

    if votes["icon_left_of_label"] and not votes["icon_right_of_label"]:
        side = "icon_left_of_label"
    elif votes["icon_right_of_label"] and not votes["icon_left_of_label"]:
        side = "icon_right_of_label"
    elif votes["icon_left_of_label"] and votes["icon_right_of_label"]:
        side = "ambiguous"
    else:
        side = "undetermined"

    return {"side": side, "votes": votes}


def extract_legend_style(legend_strings: list[dict], legend_curves: list[dict]) -> dict:
    start_line_label = _by_label(legend_strings, "START LINE")
    control_line_label = _by_label(legend_strings, "CONTROL LINE")
    corner_number_label = _by_label(legend_strings, "CORNER NUMBER")
    fia_panel_label = _by_label(legend_strings, "FIA LIGHT PANEL")
    marshal_post_label = _by_label(legend_strings, "MARSHAL POST")
    ngrip_label = _by_label(legend_strings, "NORMAL GRIP ACTIVATION")
    lgrip_label = _by_label(legend_strings, "LOW GRIP ACTIVATION")
    ot_d_label = next((s for s in legend_strings if s["text"].strip().upper() == "OT D"), None)
    ot_a_label = next((s for s in legend_strings if s["text"].strip().upper() == "OT A"), None)

    result: dict = {
        "legend_orientation": detect_legend_orientation(legend_strings, legend_curves),
        "start_line_icon": _icon_summary(_curves_in_band(legend_curves, _row_band(start_line_label))),
        "control_line_icon": _icon_summary(_curves_in_band(legend_curves, _row_band(control_line_label))),
    }

    corner_ex = nearest_example_token(legend_strings, corner_number_label)
    result["corner_number"] = _token_style(corner_ex)

    fia_ex = nearest_example_token(legend_strings, fia_panel_label)
    fia_style = _token_style(fia_ex)
    fia_rect = rect_overlapping(legend_curves, fia_ex["bbox"]) if fia_ex else None
    fia_style["rect_fill_colour"] = fia_rect["non_stroking_color"] if fia_rect else None
    fia_style["rect_stroke_colour"] = fia_rect["stroking_color"] if fia_rect else None
    fia_style["rect_bbox"] = fia_rect["bbox"] if fia_rect else None
    result["fia_light_panel"] = fia_style

    marshal_ex = nearest_example_token(legend_strings, marshal_post_label)
    result["marshal_post"] = _token_style(marshal_ex)

    result["normal_grip_activation"] = _token_style(ngrip_label)
    result["low_grip_activation"] = _token_style(lgrip_label)
    result["ot_d"] = _token_style(ot_d_label)
    result["ot_a"] = _token_style(ot_a_label)

    return result


def _colours_match(c1, c2, tol: float = COLOUR_MATCH_TOL) -> bool:
    if c1 is None or c2 is None:
        return False
    if isinstance(c1, (int, float)) and isinstance(c2, (int, float)):
        return abs(c1 - c2) <= tol
    if isinstance(c1, (tuple, list)) and isinstance(c2, (tuple, list)) and len(c1) == len(c2):
        return all(abs(a - b) <= tol for a, b in zip(c1, c2))
    return False


ZONE_LABEL_RE = re.compile(r"ZONE\s+[A-Z]?\d+", re.IGNORECASE)


def extract_straight_mode_zones(strings: list[dict], legend_strings: list[dict]) -> dict:
    ngrip_label = next((s for s in legend_strings
                         if s["text"].strip().upper() == "NORMAL GRIP ACTIVATION"), None)
    lgrip_label = next((s for s in legend_strings
                         if s["text"].strip().upper() == "LOW GRIP ACTIVATION"), None)
    ngrip_colour = ngrip_label["color"] if ngrip_label else None
    lgrip_colour = lgrip_label["color"] if lgrip_label else None

    header_row = [s for s in strings if s["text"].strip().upper()
                  in ("CIRCUIT DATA", "OVERTAKE", "STRAIGHT MODE")
                  and s["y0"] < CIRCUIT_DATA_HEADER_Y_MAX]
    if not header_row:
        return {
            "normal_grip_colour": ngrip_colour, "low_grip_colour": lgrip_colour,
            "zones": [], "normal_grip_zone_count": 0, "low_grip_zone_count": 0,
            "na_note": None,
        }
    top_y = max(s["y0"] for s in header_row)
    panel = [s for s in strings if s["y0"] < top_y and s["y0"] > 40.0]

    zone_labels = sorted((s for s in panel if ZONE_LABEL_RE.search(s["text"])),
                          key=lambda s: -s["y0"])

    zones = []
    for zl in zone_labels:
        same_row = [s for s in panel if abs(s["y0"] - zl["y0"]) <= 2.0 and s is not zl]
        normal_val = low_val = None
        unmatched = []
        for s in same_row:
            text = s["text"].strip()
            if _colours_match(s["color"], ngrip_colour):
                normal_val = text
            elif _colours_match(s["color"], lgrip_colour):
                low_val = text
            else:
                unmatched.append({"text": text, "colour": s["color"]})
        zones.append({
            "zone_label": zl["text"].strip(),
            "normal_grip_start": normal_val,
            "low_grip_start": low_val,
            "colour_unmatched_values": unmatched,
        })

    na_note = None
    if not zones:
        na_string = next((s for s in panel if s["text"].strip().upper() == "N/A"), None)
        if na_string is not None:
            na_note = ("single literal 'N/A' string found in the SM-zone column; "
                        "this track has zero straight-mode zones")

    def _present(v):
        return v is not None and v.strip().upper() != "N/A"

    return {
        "normal_grip_colour": ngrip_colour,
        "low_grip_colour": lgrip_colour,
        "zones": zones,
        "normal_grip_zone_count": sum(1 for z in zones if _present(z["normal_grip_start"])),
        "low_grip_zone_count": sum(1 for z in zones if _present(z["low_grip_start"])),
        "na_note": na_note,
    }
