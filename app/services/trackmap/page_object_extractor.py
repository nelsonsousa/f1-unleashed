"""Page object extractor."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import (
    LAParams,
    LTAnno,
    LTPage,
    LTTextBoxHorizontal,
)
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager

from app.services.circuit_map_match import is_circuit_map_label
from app.services.trackmap.pdf_cover_extractor import (
    extract_circuit_map_title,
    extract_cover_title_subtitle,
    group_lines,
    iter_page_chars,
)
from app.trackmap_core.page import collect_geometry

ANGLE_MATCH_TOL = 0.1
HORIZ_THRESH = 1.0
SIZE_TOL = 0.1

EXPECTED_LEGEND_MARKERS = [
    "START LINE",
    "CONTROL LINE",
    "CORNER NUMBER",
    "FIA LIGHT PANEL",
    "MARSHAL POST",
    "NORMAL GRIP ACTIVATION",
    "LOW GRIP ACTIVATION",
    "OT D",
    "OT A",
]

LEGEND_ROW_TOL = 3.0
LEGEND_MAX_ROW_GAP = 22.0
LEGEND_ICON_X_PROXIMITY = 25.0

CIRCUIT_DATA_HEADER_Y_MAX = 150.0

LEGEND_BORDER_STROKE_COLOUR = (1.0, 0.0, 0.0)
LEGEND_BORDER_COLOUR_TOL = 0.02
LEGEND_BORDER_CORNER_MIN_SIZE = 2.5
LEGEND_BORDER_CORNER_MAX_SIZE = 10.0
LEGEND_BORDER_CORNER_COUNT = 4


@dataclass
class FullPageExtraction:
    page_index: int
    cover_title: str
    cover_subtitle: str
    circuit_name: str
    circuit_location: str | None
    page_bbox: tuple[float, float, float, float]
    strings: list[dict] = field(default_factory=list)
    curves: list[dict] = field(default_factory=list)
    circuit_data: dict = field(default_factory=dict)
    legend_checklist: dict = field(default_factory=dict)
    legend_found: bool = False


def extract_full_circuit_map_page(pdf_path: str) -> FullPageExtraction:
    cover_title = cover_subtitle = None

    for index, page, chars in iter_page_chars(pdf_path):
        if index == 0:
            cover_title, cover_subtitle = extract_cover_title_subtitle(chars)

        if not any(is_circuit_map_label(line) for line in group_lines(chars)):
            continue

        name, location = extract_circuit_map_title(chars)

        rm = PDFResourceManager()
        device = PDFPageAggregator(rm, laparams=LAParams())
        PDFPageInterpreter(rm, device).process_page(page)
        layout: LTPage = device.get_result()

        strings = extract_strings(layout)
        curves = collect_geometry(layout)
        circuit_data = extract_circuit_data(strings)
        anchor, legend_strings, legend_curves = find_legend(strings, curves)
        checklist = build_legend_checklist(legend_strings)

        return FullPageExtraction(
            page_index=index,
            cover_title=cover_title,
            cover_subtitle=cover_subtitle,
            circuit_name=name,
            circuit_location=location,
            page_bbox=layout.bbox,
            strings=strings,
            curves=curves,
            circuit_data=circuit_data,
            legend_checklist=checklist,
            legend_found=anchor is not None,
        )

    raise ValueError(f"no circuit-map page found in {pdf_path!r}")


def _iter_text_boxes(container):
    for obj in container:
        if isinstance(obj, LTTextBoxHorizontal):
            yield obj
        elif hasattr(obj, "__iter__"):
            yield from _iter_text_boxes(obj)


def _angle_deg(ch) -> float:
    a, b = ch.matrix[0], ch.matrix[1]
    return math.degrees(math.atan2(b, a))


def extract_strings(layout: LTPage) -> list[dict]:
    strings: list[dict] = []

    def flush(chars: list, box_index: int) -> None:
        if not chars:
            return
        text = "".join(c.get_text() for c in chars)
        x0 = min(c.x0 for c in chars)
        y0 = min(c.y0 for c in chars)
        x1 = max(c.x1 for c in chars)
        y1 = max(c.y1 for c in chars)
        strings.append({
            "box_index": box_index,
            "text": text,
            "font": chars[0].fontname,
            "color": chars[0].graphicstate.ncolor,
            "size_range": [round(min(c.size for c in chars), 4),
                           round(max(c.size for c in chars), 4)],
            "angle_deg": round(_angle_deg(chars[0]), 3),
            "x0": round(x0, 3), "y0": round(y0, 3),
            "bbox": [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)],
            "n_chars": len(chars),
            "chars": [{"text": c.get_text(),
                       "bbox": [round(c.x0, 3), round(c.y0, 3), round(c.x1, 3), round(c.y1, 3)]}
                      for c in chars],
        })

    for box_index, box in enumerate(_iter_text_boxes(layout)):
        cur: list = []
        prev_char = None
        prev_line_idx = None
        for line_idx, line in enumerate(box):
            for ch in line:
                if isinstance(ch, LTAnno):
                    if ch.get_text() == " ":
                        flush(cur, box_index)
                        cur = []
                        prev_char = None
                        prev_line_idx = None
                    continue

                if prev_char is None:
                    cur = [ch]
                else:
                    same_font = ch.fontname == prev_char.fontname
                    same_color = ch.graphicstate.ncolor == prev_char.graphicstate.ncolor
                    prev_angle = _angle_deg(prev_char)
                    same_angle = abs(_angle_deg(ch) - prev_angle) <= ANGLE_MATCH_TOL
                    prev_rotated = abs(prev_angle) > HORIZ_THRESH

                    if not (same_font and same_color and same_angle):
                        flush(cur, box_index)
                        cur = [ch]
                    elif prev_rotated:
                        cur.append(ch)
                    else:
                        same_height = abs(ch.size - prev_char.size) <= SIZE_TOL
                        crossed_line = line_idx != prev_line_idx
                        if same_height and not crossed_line:
                            cur.append(ch)
                        else:
                            flush(cur, box_index)
                            cur = [ch]
                prev_char = ch
                prev_line_idx = line_idx
        flush(cur, box_index)

    return strings


def _is_legend_border_red(colour) -> bool:
    if not isinstance(colour, (tuple, list)) or len(colour) != 3:
        return False
    r, g, b = colour
    return (abs(r - LEGEND_BORDER_STROKE_COLOUR[0]) <= LEGEND_BORDER_COLOUR_TOL
            and abs(g - LEGEND_BORDER_STROKE_COLOUR[1]) <= LEGEND_BORDER_COLOUR_TOL
            and abs(b - LEGEND_BORDER_STROKE_COLOUR[2]) <= LEGEND_BORDER_COLOUR_TOL)


def _is_legend_border_corner(c: dict) -> bool:
    if c["type"] != "LTCurve" or not c["stroke"] or c["fill"]:
        return False
    if len(c["pts"]) != 4:
        return False
    if not _is_legend_border_red(c.get("stroking_color")):
        return False
    w = c["bbox"][2] - c["bbox"][0]
    h = c["bbox"][3] - c["bbox"][1]
    return (LEGEND_BORDER_CORNER_MIN_SIZE <= w <= LEGEND_BORDER_CORNER_MAX_SIZE
            and LEGEND_BORDER_CORNER_MIN_SIZE <= h <= LEGEND_BORDER_CORNER_MAX_SIZE)


def find_legend_border(curves: list[dict]) -> list[float] | None:
    corners = [c for c in curves if _is_legend_border_corner(c)]
    if len(corners) != LEGEND_BORDER_CORNER_COUNT:
        return None

    x0 = min(c["bbox"][0] for c in corners)
    y0 = min(c["bbox"][1] for c in corners)
    x1 = max(c["bbox"][2] for c in corners)
    y1 = max(c["bbox"][3] for c in corners)
    return [x0, y0, x1, y1]


def _strings_inside_bbox(strings: list[dict], bbox: list[float], exclude=None) -> list[dict]:
    x0, y0, x1, y1 = bbox
    return [s for s in strings if s is not exclude
            and x0 <= s["bbox"][0] and s["bbox"][2] <= x1
            and y0 <= s["bbox"][1] and s["bbox"][3] <= y1]


def _curves_inside_bbox(curves: list[dict], bbox: list[float]) -> list[dict]:
    x0, y0, x1, y1 = bbox
    return [c for c in curves
            if x0 <= c["bbox"][0] and c["bbox"][2] <= x1
            and y0 <= c["bbox"][1] and c["bbox"][3] <= y1]


def find_legend(strings: list[dict], curves: list[dict]):
    anchor = next((s for s in strings if s["text"].strip().upper() == "LEGEND"), None)
    if anchor is None:
        return None, [], []

    border_bbox = find_legend_border(curves)
    if border_bbox is not None:
        legend_strings = _strings_inside_bbox(strings, border_bbox, exclude=anchor)
        legend_curves = _curves_inside_bbox(curves, border_bbox)
        return anchor, legend_strings, legend_curves

    candidates = sorted(
        (s for s in strings if s is not anchor and s["y0"] < anchor["y0"] and s["x0"] > 400.0),
        key=lambda s: -s["y0"])

    rows: list[list[dict]] = []
    for s in candidates:
        if rows and abs(rows[-1][0]["y0"] - s["y0"]) <= LEGEND_ROW_TOL:
            rows[-1].append(s)
        else:
            rows.append([s])

    kept_rows = []
    prev_y = anchor["y0"]
    for row in rows:
        row_y = row[0]["y0"]
        if prev_y - row_y > LEGEND_MAX_ROW_GAP:
            break
        kept_rows.append(row)
        prev_y = row_y

    legend_strings = [s for row in kept_rows for s in row]

    if legend_strings:
        lx0 = min(s["bbox"][0] for s in legend_strings + [anchor])
        ly0 = min(s["bbox"][1] for s in legend_strings + [anchor])
        lx1 = max(s["bbox"][2] for s in legend_strings + [anchor])
        ly1 = max(s["bbox"][3] for s in legend_strings + [anchor])
        containing = [c for c in curves if c["bbox"][0] <= lx0 and c["bbox"][1] <= ly0
                      and c["bbox"][2] >= lx1 and c["bbox"][3] >= ly1
                      and (c["bbox"][2] - c["bbox"][0]) * (c["bbox"][3] - c["bbox"][1])
                      < 4 * (lx1 - lx0) * (ly1 - ly0)]
        if containing:
            box = min(containing, key=lambda c: (c["bbox"][2] - c["bbox"][0]) * (c["bbox"][3] - c["bbox"][1]))
            legend_curves = [c for c in curves if c["bbox"][0] >= box["bbox"][0] - 0.5
                              and c["bbox"][1] >= box["bbox"][1] - 0.5
                              and c["bbox"][2] <= box["bbox"][2] + 0.5
                              and c["bbox"][3] <= box["bbox"][3] + 0.5]
            return anchor, legend_strings, legend_curves

    legend_curves = []
    col_x0 = min(s["bbox"][0] for s in legend_strings + [anchor]) - LEGEND_ICON_X_PROXIMITY
    col_x1 = max(s["bbox"][2] for s in legend_strings + [anchor]) + LEGEND_ICON_X_PROXIMITY
    for row in kept_rows:
        row_y0 = min(s["bbox"][1] for s in row) - 1.0
        row_y1 = max(s["bbox"][3] for s in row) + 1.0
        for c in curves:
            cb = c["bbox"]
            if cb[1] >= row_y0 and cb[3] <= row_y1 and cb[0] >= col_x0 and cb[2] <= col_x1:
                legend_curves.append(c)

    return anchor, legend_strings, legend_curves


def build_legend_checklist(legend_strings: list[dict]) -> dict:
    found_labels = {s["text"].strip().upper() for s in legend_strings}
    return {marker: marker in found_labels for marker in EXPECTED_LEGEND_MARKERS}


CIRCUIT_DATA_PANEL_Y_MIN = 40.0


def find_circuit_data_panel_bbox(strings: list[dict]) -> tuple[float, float, float, float] | None:
    header_row = [s for s in strings if s["text"].strip().upper()
                  in ("CIRCUIT DATA", "OVERTAKE", "STRAIGHT MODE")
                  and s["y0"] < CIRCUIT_DATA_HEADER_Y_MAX]
    if not header_row:
        return None
    top_y = max(s["y0"] for s in header_row)
    return (-math.inf, 0.0, math.inf, top_y)


def extract_circuit_data(strings: list[dict]) -> dict:
    panel_bbox = find_circuit_data_panel_bbox(strings)
    if panel_bbox is None:
        return {}
    _, _, _, top_y = panel_bbox
    panel = [s for s in strings if s["y0"] < top_y and s["y0"] > CIRCUIT_DATA_PANEL_Y_MIN]

    result: dict = {}
    cl_label = next((s for s in panel if "centreline length" in s["text"].lower()), None)
    if cl_label is not None:
        same_row = [s for s in panel if abs(s["y0"] - cl_label["y0"]) <= 2.0 and s is not cl_label]
        result["circuit_centreline_length"] = same_row[0]["text"].strip() if same_row else None

    for n, label in ((1, "SECTOR 1"), (2, "SECTOR 2"), (3, "SECTOR 3")):
        sec = next((s for s in panel if s["text"].strip().upper() == label), None)
        if sec is None:
            continue
        same_row = [s for s in panel if abs(s["y0"] - sec["y0"]) <= 2.0 and s["x0"] > sec["x0"]]
        same_row.sort(key=lambda s: s["x0"])
        col_vals = [s for s in same_row if s["x0"] < 200]
        result[f"sector{n}_length"] = col_vals[0]["text"].strip() if col_vals else None

    for key, label in (("s1_marker_location", "INTERMEDIATE 1"),
                        ("s2_marker_location", "INTERMEDIATE 2"),
                        ("speed_trap_location", "SPEED TRAP")):
        marker = next((s for s in panel if label.lower() in s["text"].lower()), None)
        if marker is None:
            continue
        same_row = [s for s in panel if abs(s["y0"] - marker["y0"]) <= 2.0
                    and 150 <= s["x0"] <= 220]
        result[key] = same_row[0]["text"].strip() if same_row else None

    det = next((s for s in panel if s["text"].strip().upper() == "DETECTION"), None)
    act = next((s for s in panel if s["text"].strip().upper() == "ACTIVATION"), None)
    for key, hdr in (("ot_detection_location", det), ("ot_activation_location", act)):
        if hdr is None:
            continue
        same_row = [s for s in panel if abs(s["y0"] - hdr["y0"]) <= 2.0
                    and 250 <= s["x0"] <= 420]
        result[key] = same_row[0]["text"].strip() if same_row else None

    zone_labels = sorted(
        (s for s in panel if re.search(r"ZONE\s+[A-Z]?\d+", s["text"], re.IGNORECASE)),
        key=lambda s: -s["y0"])
    result["straight_mode_zone_count"] = len(zone_labels)
    zones = []
    for zl in zone_labels:
        same_row = [s for s in panel if abs(s["y0"] - zl["y0"]) <= 2.0 and s is not zl]
        same_row.sort(key=lambda s: s["x0"])
        values = same_row[-2:]
        left = values[0]["text"].strip() if len(values) >= 1 else None
        right = values[-1]["text"].strip() if len(values) >= 2 else None
        zones.append({"zone_label": zl["text"].strip(),
                       "normal_grip_location": left, "low_grip_location": right})
    result["straight_mode_zones"] = zones
    return result


def _effective_colour_key(obj: dict) -> str:
    if obj["fill"] and obj["non_stroking_color"] is not None:
        return f"fill_{obj['non_stroking_color']}"
    if obj["stroke"] and obj["stroking_color"] is not None:
        return f"stroke_{obj['stroking_color']}"
    return "none"


def _sanitize_filename(key: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.\-]", "_", key)


def _svg_colour_css(obj: dict) -> str:
    color = obj["non_stroking_color"] if obj["fill"] else obj["stroking_color"]
    if color is None:
        return "black"
    if isinstance(color, (int, float)):
        v = int(round(color * 255))
        return f"rgb({v},{v},{v})"
    if isinstance(color, tuple) and len(color) == 3:
        r, g, b = (int(round(c * 255)) for c in color)
        return f"rgb({r},{g},{b})"
    if isinstance(color, tuple) and len(color) == 4:
        c, m, y, k = color
        r = int(round(255 * (1 - c) * (1 - k)))
        g = int(round(255 * (1 - m) * (1 - k)))
        b = int(round(255 * (1 - y) * (1 - k)))
        return f"rgb({r},{g},{b})"
    return "black"


def render_colour_svgs(curves: list[dict], page_bbox: tuple[float, float, float, float],
                        out_dir) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    x0, y0, x1, y1 = page_bbox
    width, height = x1 - x0, y1 - y0

    buckets: dict[str, list[dict]] = {}
    for obj in curves:
        buckets.setdefault(_effective_colour_key(obj), []).append(obj)

    written: dict[str, str] = {}
    for key, objs in buckets.items():
        shapes = []
        for obj in objs:
            points = " ".join(f"{px - x0:.2f},{y1 - py:.2f}" for px, py in obj["pts"])
            css = _svg_colour_css(obj)
            if obj["fill"]:
                shapes.append(f'<polygon points="{points}" fill="{css}" stroke="none" />')
            else:
                shapes.append(f'<polyline points="{points}" fill="none" stroke="{css}" stroke-width="0.5" />')

        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.2f}" height="{height:.2f}" '
            f'viewBox="0 0 {width:.2f} {height:.2f}">\n'
            f'<rect width="100%" height="100%" fill="white" />\n'
            + "\n".join(shapes) + "\n</svg>\n"
        )
        path = out_dir / f"{_sanitize_filename(key)}.svg"
        path.write_text(svg)
        written[key] = str(path)

    return written
