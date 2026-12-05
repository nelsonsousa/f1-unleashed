"""Checkered flag matcher."""

from __future__ import annotations

import io
import logging
import math
from dataclasses import dataclass, field

import cairosvg
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app import parse_alerts
from app.services.trackmap.centerline_extractor import extract_black_triangle_family
from app.services.trackmap.centerline_extractor_v4 import extract_v4_from_black_triangles
from app.services.trackmap.legend_style_extractor import _by_label, _curves_in_band, _row_band
from app.services.trackmap.page_object_extractor import find_legend, find_legend_border

logger = logging.getLogger(__name__)

Point = tuple[float, float]
Triangle = tuple[Point, Point, Point]
BBox = tuple[float, float, float, float]

START_LINE_LABEL = "START LINE"
CONTROL_LINE_LABEL = "CONTROL LINE"

ROTATION_INITIAL_STEP_DEG = 5.0
ROTATION_TERMINATION_REL_TOL = 1e-9
COLOUR_MATCH_TOL = 0.02
BLACK_COLOUR_TOL = 0.05

RAW_MAX_WINNER_DIFF = 0.2
RAW_MIN_MARGIN_RATIO = 2.0
NET_RAW_CEILING = 0.5
NET_MAX_WINNER_DIFF = 0.1
NET_MIN_MARGIN_RATIO = 2.0
MATCHED_WIDTH_PX = 512
DEGENERATE_DIMENSION_TOL = 1.0

CHECKERED_MIN_AREA_RATIO = 0.9


class CheckeredFlagNotFoundError(Exception):
    pass


def _bbox_of_tris(tris: list[Triangle]) -> BBox:
    xs = [p[0] for t in tris for p in t]
    ys = [p[1] for t in tris for p in t]
    return (min(xs), min(ys), max(xs), max(ys))


def _rotate_pts(pts, angle_deg: float, cx: float, cy: float) -> list[Point]:
    rad = math.radians(angle_deg)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    return [(cx + (x - cx) * cos_a - (y - cy) * sin_a, cy + (x - cx) * sin_a + (y - cy) * cos_a)
            for x, y in pts]


def _rotate_tris(tris: list[Triangle], angle_deg: float, cx: float, cy: float) -> list[Triangle]:
    if not angle_deg:
        return tris
    return [tuple(_rotate_pts(t, angle_deg, cx, cy)) for t in tris]


BBOX_OVERLAP_TOL = 0.1


def _bboxes_overlap(a: BBox, b: BBox, tol: float = BBOX_OVERLAP_TOL) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return ax0 - tol <= bx1 and ax1 + tol >= bx0 and ay0 - tol <= by1 and ay1 + tol >= by0


def _union_find_exact(boxes: list[BBox]) -> list[list[int]]:
    n = len(boxes)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        for j in range(i + 1, n):
            if _bboxes_overlap(boxes[i], boxes[j]):
                union(i, j)

    clusters: dict[int, list[int]] = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(i)
    return list(clusters.values())


def _directional_minimize(area_fn, start_angle: float, step: float) -> tuple[float, float]:
    center_area = area_fn(start_angle)
    left_area = area_fn(start_angle - step)
    right_area = area_fn(start_angle + step)

    if left_area < center_area and left_area <= right_area:
        direction, best_angle, best_area = -1, start_angle - step, left_area
    elif right_area < center_area:
        direction, best_angle, best_area = 1, start_angle + step, right_area
    else:
        return start_angle, center_area

    while True:
        next_angle = best_angle + direction * step
        next_area = area_fn(next_angle)
        if next_area < best_area:
            best_angle, best_area = next_angle, next_area
        else:
            break
    return best_angle, best_area


def _coarse_to_fine_best_angle(area_sum_at) -> float:
    angle = 0.0
    step = ROTATION_INITIAL_STEP_DEG
    while True:
        angle, best_area = _directional_minimize(area_sum_at, angle, step)
        next_step = step / 10.0
        lo_area = area_sum_at(angle - next_step)
        hi_area = area_sum_at(angle + next_step)
        if (math.isclose(lo_area, best_area, rel_tol=ROTATION_TERMINATION_REL_TOL)
                and math.isclose(hi_area, best_area, rel_tol=ROTATION_TERMINATION_REL_TOL)):
            return angle
        step = next_step


def _best_rotation(tris: list[Triangle]) -> tuple[float, float, float]:
    all_pts = [p for t in tris for p in t]
    cx = sum(p[0] for p in all_pts) / len(all_pts)
    cy = sum(p[1] for p in all_pts) / len(all_pts)

    def area_sum_at(angle: float) -> float:
        total = 0.0
        for t in tris:
            rpts = _rotate_pts(t, angle, cx, cy)
            x0, y0, x1, y1 = _bbox_of_tris([rpts])
            total += (x1 - x0) * (y1 - y0)
        return total

    best_angle = _coarse_to_fine_best_angle(area_sum_at)
    return best_angle, cx, cy


IndexedTriangle = tuple[int, Triangle]


def _resolve_geometric_class(items: list[IndexedTriangle]) -> list[list[IndexedTriangle]]:
    if len(items) <= 1:
        return [items] if items else []

    boxes = [_bbox_of_tris([t]) for _, t in items]
    class_groups = _union_find_exact(boxes)
    classes = [[items[i] for i in group] for group in class_groups]

    if len(classes) > 1:
        class_boxes = [_bbox_of_tris([t for _, t in cls]) for cls in classes]
        raw_merge_groups = _union_find_exact(class_boxes)
        merged_classes: list[list[IndexedTriangle]] = []
        for group in raw_merge_groups:
            if len(group) == 1:
                merged_classes.append(classes[group[0]])
                continue
            combined_tris = [t for ci in group for _, t in classes[ci]]
            angle, cx, cy = _best_rotation(combined_tris)
            rotated_class_boxes = [
                _bbox_of_tris([_rotate_pts(t, angle, cx, cy) for _, t in classes[ci]])
                for ci in group
            ]
            confirm_groups = _union_find_exact(rotated_class_boxes)
            if len(confirm_groups) <= 1:
                merged_classes.append([item for ci in group for item in classes[ci]])
            else:
                for confirmed in confirm_groups:
                    merged_classes.append(
                        [item for k in confirmed for item in classes[group[k]]])
        classes = merged_classes

    out: list[list[IndexedTriangle]] = []
    for cls in classes:
        if len(cls) <= 1:
            out.append(cls)
            continue
        angle, cx, cy = _best_rotation([t for _, t in cls])
        rotated_boxes = [_bbox_of_tris([_rotate_pts(t, angle, cx, cy)]) for _, t in cls]
        sub_groups = _union_find_exact(rotated_boxes)
        if len(sub_groups) <= 1:
            out.append(cls)
        else:
            for group in sub_groups:
                out.extend(_resolve_geometric_class([cls[i] for i in group]))
    return out


def _split_by_index_gaps(cls: list[IndexedTriangle]) -> list[list[Triangle]]:
    ordered = sorted(cls, key=lambda pair: pair[0])
    out: list[list[Triangle]] = []
    current: list[IndexedTriangle] = [ordered[0]]
    for idx, tri in ordered[1:]:
        if idx == current[-1][0] + 1:
            current.append((idx, tri))
        else:
            out.append([t for _, t in current])
            current = [(idx, tri)]
    out.append([t for _, t in current])
    return out


def split_colour_family_into_components(indexed_triangles: list[IndexedTriangle]) -> list[list[Triangle]]:
    if not indexed_triangles:
        return []
    components: list[list[Triangle]] = []
    for cls in _resolve_geometric_class(indexed_triangles):
        components.extend(_split_by_index_gaps(cls))
    return components


def _colour_darkness(colour) -> float:
    if isinstance(colour, (int, float)):
        return float(colour)
    if isinstance(colour, (tuple, list)) and colour:
        return sum(colour) / len(colour)
    return 1.0


def _is_black_colour(colour) -> bool:
    return colour is not None and _colour_darkness(colour) <= BLACK_COLOUR_TOL


def _colours_match(c1, c2, tol: float = COLOUR_MATCH_TOL) -> bool:
    if c1 is None or c2 is None:
        return False
    if isinstance(c1, (int, float)) and isinstance(c2, (int, float)):
        return abs(c1 - c2) <= tol
    if isinstance(c1, (tuple, list)) and isinstance(c2, (tuple, list)) and len(c1) == len(c2):
        return all(abs(a - b) <= tol for a, b in zip(c1, c2))
    return False


def _bbox_of_curves(curves: list[dict]) -> BBox:
    x0 = min(c["bbox"][0] for c in curves)
    y0 = min(c["bbox"][1] for c in curves)
    x1 = max(c["bbox"][2] for c in curves)
    y1 = max(c["bbox"][3] for c in curves)
    return (x0, y0, x1, y1)


@dataclass
class LegendIcon:
    label: str
    bbox: BBox
    shapes: list[dict]
    colour: object
    is_black: bool


def fetch_legend_icon(strings: list[dict], curves: list[dict], label: str) -> LegendIcon | None:
    anchor, legend_strings, legend_curves = find_legend(strings, curves)
    if anchor is None:
        return None
    lbl = _by_label(legend_strings, label)
    if lbl is None:
        return None
    row_curves = _curves_in_band(legend_curves, _row_band(lbl))
    if not row_curves:
        return None

    fill_curves = [c for c in row_curves if c["fill"] and c["non_stroking_color"] is not None]
    colours = {c["non_stroking_color"] for c in fill_curves}
    darkest = min(colours, key=_colour_darkness) if colours else None

    bbox = _bbox_of_curves(row_curves)
    return LegendIcon(label=label, bbox=bbox, shapes=row_curves, colour=darkest,
                       is_black=_is_black_colour(darkest))


def _legend_exclusion_bbox(strings: list[dict], curves: list[dict]) -> BBox | None:
    border = find_legend_border(curves)
    if border is not None:
        return tuple(border)
    anchor, legend_strings, legend_curves = find_legend(strings, curves)
    if anchor is None:
        return None
    items = legend_strings + legend_curves + [anchor]
    x0 = min(i["bbox"][0] for i in items)
    y0 = min(i["bbox"][1] for i in items)
    x1 = max(i["bbox"][2] for i in items)
    y1 = max(i["bbox"][3] for i in items)
    return (x0, y0, x1, y1)


def _track_triangle_set(curves: list[dict], slug: str) -> set[Triangle]:
    black = extract_black_triangle_family(curves)
    if not black:
        return set()
    result = extract_v4_from_black_triangles(black, slug)
    return {tuple(t) for t in result.even_triangles + result.odd_triangles}


def _exclude_track_index_range(raw_pool: list[Triangle],
                                track_tris: set[Triangle]) -> list[IndexedTriangle]:
    recognized_indices = [i for i, t in enumerate(raw_pool) if t in track_tris]
    if not recognized_indices:
        return list(enumerate(raw_pool))
    lo, hi = min(recognized_indices), max(recognized_indices)
    return [(i, t) for i, t in enumerate(raw_pool) if not (lo <= i <= hi)]


def collect_colour_family(curves: list[dict], colour, exclude_bbox: BBox | None,
                           claimed: set[Triangle] | None = None) -> list[Triangle]:

    def outside_legend(c: dict) -> bool:
        if exclude_bbox is None:
            return True
        bx0, by0, bx1, by1 = exclude_bbox
        cb = c["bbox"]
        return cb[2] < bx0 or cb[0] > bx1 or cb[3] < by0 or cb[1] > by1

    def matches_colour(c: dict) -> bool:
        if c["fill"]:
            return _colours_match(c["non_stroking_color"], colour)
        if c["stroke"]:
            return _colours_match(c["stroking_color"], colour)
        return False

    def not_claimed(tri: Triangle) -> bool:
        return claimed is None or tri not in claimed

    return [
        tri for c in curves
        if len(c["pts"]) == 3
        and matches_colour(c)
        and outside_legend(c)
        for tri in [tuple(tuple(p) for p in c["pts"])]
        if not_claimed(tri)
    ]


@dataclass
class ComparisonDetail:
    score: float
    rejected_reason: str | None
    icon_raster: np.ndarray | None = None
    cand_raster: np.ndarray | None = None
    pre_rotate: float = 0.0
    flip_x: bool = False
    flip_y: bool = False
    diff_score_3x3: float | None = None
    diff_score_5x5: float | None = None
    diff_score_blur: float | None = None
    net_diff_score: float | None = None


BLUR_SIGMA_PX = 2.0
BLUR_PENALTY_EXPONENT = 2.0


def _majority_vote_diff_score(disagree: np.ndarray, block: int) -> float:
    h, w = disagree.shape
    pad_h, pad_w = (-h) % block, (-w) % block
    if pad_h or pad_w:
        disagree = np.pad(disagree, ((0, pad_h), (0, pad_w)), mode="constant", constant_values=False)
    h2, w2 = disagree.shape
    block_means = disagree.reshape(h2 // block, block, w2 // block, block).mean(axis=(1, 3))
    return float((block_means > 0.5).mean())


def _blur_penalty_diff_score(disagree: np.ndarray) -> float:
    img = Image.fromarray((disagree.astype(np.float32) * 255.0).astype(np.uint8), mode="L")
    blurred = img.filter(ImageFilter.GaussianBlur(radius=BLUR_SIGMA_PX))
    arr = np.asarray(blurred, dtype=np.float64) / 255.0
    return float(np.mean(arr ** BLUR_PENALTY_EXPONENT))


def _force_portrait_tris(tris: list[Triangle], bbox: BBox) -> tuple[list[Triangle], BBox]:
    x0, y0, x1, y1 = bbox
    if (x1 - x0) > (y1 - y0):
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        tris = _rotate_tris(tris, 90.0, cx, cy)
        bbox = _bbox_of_tris(tris)
    return tris, bbox


def _force_portrait_shapes(shapes: list[dict], bbox: BBox) -> tuple[list[dict], BBox]:
    x0, y0, x1, y1 = bbox
    if (x1 - x0) > (y1 - y0):
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        shapes = _rotate_shapes(shapes, 90.0, cx, cy)
        bbox = _bbox_of_shapes(shapes)
    return shapes, bbox


def _scale_tris(tris: list[Triangle], s: float) -> list[Triangle]:
    return [tuple((x * s, y * s) for x, y in t) for t in tris]


def _rasterize_tris_clipped(tris: list[Triangle], bbox: BBox, px_per_unit: float,
                             height_px: int, width_px: int) -> np.ndarray:
    img = Image.new("L", (width_px, height_px), color=255)
    draw = ImageDraw.Draw(img)
    x0, y0, x1, y1 = bbox
    for t in tris:
        px = [((x - x0) * px_per_unit, (y1 - y) * px_per_unit) for x, y in t]
        draw.polygon(px, fill=0)
    return np.array(img)


def _bbox_of_points(pts: list[Point]) -> BBox:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _bbox_of_shapes(shapes: list[dict]) -> BBox:
    return _bbox_of_points([p for s in shapes for p in s["pts"]])


def _icon_best_rotation(shapes: list[dict]) -> tuple[float, float, float]:
    all_pts = [p for s in shapes for p in s["pts"]]
    cx = sum(p[0] for p in all_pts) / len(all_pts)
    cy = sum(p[1] for p in all_pts) / len(all_pts)

    def area_sum_at(angle: float) -> float:
        total = 0.0
        for s in shapes:
            rpts = _rotate_pts(s["pts"], angle, cx, cy)
            x0, y0, x1, y1 = _bbox_of_points(rpts)
            total += (x1 - x0) * (y1 - y0)
        return total

    best_angle = _coarse_to_fine_best_angle(area_sum_at)
    return best_angle, cx, cy


def _rotate_shapes(shapes: list[dict], angle_deg: float, cx: float, cy: float) -> list[dict]:
    if not angle_deg:
        return shapes
    return [{**s, "pts": _rotate_pts(s["pts"], angle_deg, cx, cy)} for s in shapes]


def _icon_scale_shapes(shapes: list[dict], s: float) -> list[dict]:
    return [{**shp, "pts": [(x * s, y * s) for x, y in shp["pts"]],
             "linewidth": (shp.get("linewidth") or 0) * s} for shp in shapes]


def _svg_colour(colour) -> str:
    if colour is None:
        return "none"
    if isinstance(colour, (int, float)):
        v = round(max(0.0, min(1.0, colour)) * 255)
        return f"rgb({v},{v},{v})"
    if isinstance(colour, (tuple, list)) and len(colour) == 3:
        r, g, b = (round(max(0.0, min(1.0, c)) * 255) for c in colour)
        return f"rgb({r},{g},{b})"
    return "black"


def render_shapes_svg(shapes: list[dict], viewbox: tuple[float, float, float, float]) -> str:
    vb_x0, vb_y0, vb_w, vb_h = viewbox
    elems = [f'<rect x="{vb_x0:.3f}" y="{vb_y0:.3f}" width="{vb_w:.3f}" height="{vb_h:.3f}" fill="white"/>']
    for s in shapes:
        pts = [(x, vb_y0 + vb_h - (y - vb_y0)) for x, y in s["pts"]]
        pts_str = " ".join(f"{x:.3f},{y:.3f}" for x, y in pts)
        stroke_width = s.get("linewidth") or 0
        if s["fill"]:
            fill = _svg_colour(s["non_stroking_color"])
            stroke = _svg_colour(s["stroking_color"]) if s["stroke"] else "none"
            elems.append(f'<polygon points="{pts_str}" fill="{fill}" '
                         f'stroke="{stroke}" stroke-width="{stroke_width}"/>')
        else:
            stroke = _svg_colour(s["stroking_color"]) if s["stroke"] else "none"
            elems.append(f'<polyline points="{pts_str}" fill="none" '
                         f'stroke="{stroke}" stroke-width="{stroke_width}"/>')
    body = "".join(elems)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="{vb_x0:.3f} {vb_y0:.3f} {vb_w:.3f} {vb_h:.3f}">{body}</svg>')


def _rasterize_icon_shapes_clipped(shapes: list[dict], bbox: BBox,
                                    px_per_unit: float) -> tuple[np.ndarray, int]:
    x0, y0, x1, y1 = bbox
    world_w, world_h = x1 - x0, y1 - y0
    width_px = round(world_w * px_per_unit)
    height_px = max(1, round(world_h * px_per_unit))
    svg = render_shapes_svg(shapes, (x0, y0, world_w, world_h))
    png_bytes = cairosvg.svg2png(bytestring=svg.encode("utf-8"), output_width=width_px,
                                  output_height=height_px)
    img = Image.open(io.BytesIO(png_bytes)).convert("L")
    arr = np.array(img)
    return np.where(arr < 128, 0, 255).astype(np.uint8), height_px


def _triangle_area(pts: list[Point]) -> float:
    (x0, y0), (x1, y1), (x2, y2) = pts
    return abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)) / 2.0


def _filter_checkered_triangles(tris: list[Triangle]) -> list[Triangle]:
    if not tris:
        return []
    areas = [_triangle_area(t) for t in tris]
    avg_area = sum(areas) / len(areas)
    threshold = CHECKERED_MIN_AREA_RATIO * avg_area
    return [t for t, area in zip(tris, areas) if area >= threshold]


def _filter_checkered_icon_shapes(shapes: list[dict]) -> list[dict]:
    filled_tris = [s for s in shapes if s["fill"] and len(s["pts"]) == 3]
    if not filled_tris:
        return []
    areas = [_triangle_area(s["pts"]) for s in filled_tris]
    avg_area = sum(areas) / len(areas)
    threshold = CHECKERED_MIN_AREA_RATIO * avg_area
    return [s for s, area in zip(filled_tris, areas) if area >= threshold]


def compare_icon_to_candidate(icon_shapes: list[dict], cand_tris: list[Triangle]) -> ComparisonDetail:
    if not icon_shapes or not cand_tris:
        return ComparisonDetail(score=0.0, rejected_reason="empty shape set")

    icon_angle, icx, icy = _icon_best_rotation(icon_shapes)
    icon_rot = _rotate_shapes(icon_shapes, icon_angle, icx, icy)
    icon_bbox = _bbox_of_shapes(icon_rot)
    icon_rot, icon_bbox = _force_portrait_shapes(icon_rot, icon_bbox)

    cand_angle, ccx, ccy = _best_rotation(cand_tris)
    cand_rot = _rotate_tris(cand_tris, cand_angle, ccx, ccy)
    cand_bbox = _bbox_of_tris(cand_rot)
    cand_rot, cand_bbox = _force_portrait_tris(cand_rot, cand_bbox)

    iw, ih = icon_bbox[2] - icon_bbox[0], icon_bbox[3] - icon_bbox[1]
    cw, ch = cand_bbox[2] - cand_bbox[0], cand_bbox[3] - cand_bbox[1]
    if iw < DEGENERATE_DIMENSION_TOL or ih < DEGENERATE_DIMENSION_TOL \
            or cw < DEGENERATE_DIMENSION_TOL or ch < DEGENERATE_DIMENSION_TOL:
        return ComparisonDetail(score=0.0, rejected_reason="degenerate bbox (near-zero width/height)")

    icon_px_per_unit = MATCHED_WIDTH_PX / iw
    icon_raster, icon_height_px = _rasterize_icon_shapes_clipped(icon_rot, icon_bbox, icon_px_per_unit)

    best_score, best_raster, best_variant, best_icon_raster = 0.0, None, (0.0, False, False), None
    best_variant_tris = best_v_bbox = best_v_px_per_unit = best_v_height_px = None
    for flip_x in (False, True):
        for flip_y in (False, True):
            variant = [tuple((-x if flip_x else x, -y if flip_y else y) for x, y in t)
                       for t in cand_rot]
            v_bbox = _bbox_of_tris(variant)
            v_w, v_h = v_bbox[2] - v_bbox[0], v_bbox[3] - v_bbox[1]
            v_px_per_unit = MATCHED_WIDTH_PX / v_w
            v_height_px = max(1, round(v_h * v_px_per_unit))

            cand_raster = _rasterize_tris_clipped(variant, v_bbox, v_px_per_unit,
                                                   v_height_px, MATCHED_WIDTH_PX)

            overlap_h = min(icon_height_px, v_height_px)
            total_h = max(icon_height_px, v_height_px)
            true_pixels = int((icon_raster[:overlap_h] == cand_raster[:overlap_h]).sum())
            total_pixels = MATCHED_WIDTH_PX * total_h
            score = true_pixels / total_pixels

            if score > best_score:
                best_score, best_raster = score, cand_raster
                best_variant = (0.0, flip_x, flip_y)
                best_icon_raster = icon_raster
                best_variant_tris = variant
                best_v_bbox, best_v_px_per_unit, best_v_height_px = v_bbox, v_px_per_unit, v_height_px

    overlap_h = min(best_icon_raster.shape[0], best_raster.shape[0])
    disagree = best_icon_raster[:overlap_h] != best_raster[:overlap_h]
    diff_3x3 = _majority_vote_diff_score(disagree, 3)
    diff_5x5 = _majority_vote_diff_score(disagree, 5)
    diff_blur = _blur_penalty_diff_score(disagree)

    icon_shapes_net = _filter_checkered_icon_shapes(icon_rot)
    cand_tris_net = _filter_checkered_triangles(best_variant_tris)
    if icon_shapes_net and cand_tris_net:
        icon_raster_net, icon_height_px_net = _rasterize_icon_shapes_clipped(
            icon_shapes_net, icon_bbox, icon_px_per_unit)
        cand_raster_net = _rasterize_tris_clipped(
            cand_tris_net, best_v_bbox, best_v_px_per_unit, best_v_height_px, MATCHED_WIDTH_PX)
        overlap_h_net = min(icon_height_px_net, cand_raster_net.shape[0])
        disagree_net = icon_raster_net[:overlap_h_net] != cand_raster_net[:overlap_h_net]
        net_diff_score = float(disagree_net.sum() / disagree_net.size)
    else:
        net_diff_score = 1.0

    return ComparisonDetail(score=best_score, rejected_reason=None, icon_raster=best_icon_raster,
                             cand_raster=best_raster, pre_rotate=best_variant[0],
                             flip_x=best_variant[1], flip_y=best_variant[2],
                             diff_score_3x3=diff_3x3, diff_score_5x5=diff_5x5,
                             diff_score_blur=diff_blur, net_diff_score=net_diff_score)


@dataclass
class MatchAttempt:
    n_triangles: int
    bbox: BBox
    tris: list[Triangle]
    score: float
    diff_score: float | None
    rejected_reason: str | None
    detail: ComparisonDetail = field(repr=False)


def match_icon_against_page(strings: list[dict], curves: list[dict], slug: str,
                             label: str, claimed: set[Triangle] | None = None
                             ) -> tuple[LegendIcon, list[MatchAttempt]]:
    icon = fetch_legend_icon(strings, curves, label)
    if icon is None:
        raise CheckeredFlagNotFoundError(f"{slug}: {label} legend row not found or empty")

    exclude_bbox = _legend_exclusion_bbox(strings, curves)
    raw_pool = collect_colour_family(curves, icon.colour, exclude_bbox, claimed=claimed)
    if icon.is_black:
        track_tris = _track_triangle_set(curves, slug)
        indexed_candidates = _exclude_track_index_range(raw_pool, track_tris)
    else:
        indexed_candidates = list(enumerate(raw_pool))

    components = split_colour_family_into_components(indexed_candidates)

    attempts: list[MatchAttempt] = []
    for comp in components:
        detail = compare_icon_to_candidate(icon.shapes, comp)
        diff_score = None if detail.rejected_reason is not None else 1.0 - detail.score
        attempts.append(MatchAttempt(n_triangles=len(comp), bbox=_bbox_of_tris(comp), tris=comp,
                                      score=detail.score, diff_score=diff_score,
                                      rejected_reason=detail.rejected_reason, detail=detail))
    attempts.sort(key=lambda a: (a.diff_score if a.diff_score is not None else 1.0))
    return icon, attempts


def describe_decision_failure(attempts: list[MatchAttempt], label: str) -> str:
    total = len(attempts)
    scored = sorted((a for a in attempts if a.rejected_reason is None), key=lambda a: a.diff_score)

    if len(scored) < 2:
        return (f"{label}: only {len(scored)} scorable component(s) among {total} total "
                f"candidates -- a winner requires a genuine runner-up to establish a "
                f"margin, so no decision could be made.")

    best, runner_up = scored[0], scored[1]
    d1, d2 = best.diff_score, runner_up.diff_score
    n1, n2 = best.detail.net_diff_score, runner_up.detail.net_diff_score

    def ratio(hi: float, lo: float) -> str:
        return "inf" if lo == 0.0 else f"{hi / lo:.2f}x"

    raw_margin = ratio(d2, d1)
    net_margin = ratio(n2, n1)

    header = (f"{label}: no candidate cleared either acceptance path among {total} total "
              f"components ({len(scored)} scorable).")
    winner_line = (f"  Winner:    n_triangles={best.n_triangles} raw diff_score={d1:.4f} "
                   f"net diff_score={n1:.4f}")
    runner_line = (f"  Runner-up: n_triangles={runner_up.n_triangles} raw diff_score={d2:.4f} "
                   f"net diff_score={n2:.4f}")
    margin_line = f"  Margins (runner-up / winner): raw={raw_margin} net={net_margin}"

    if d1 == 0.0 and d2 == 0.0:
        raw_reason = ("winner and runner-up both scored a literal perfect raw diff_score "
                       "of 0.0 -- a tie, treated as ambiguous, never resolved to either "
                       "one; the net fallback is not attempted in this case")
        net_reason = "not evaluated (raw path tied at 0.0, so decide_winner returns before trying net)"
    else:
        raw_diff_ok = d1 < RAW_MAX_WINNER_DIFF
        raw_margin_ok = d1 == 0.0 or (d2 / d1) >= RAW_MIN_MARGIN_RATIO
        if not raw_diff_ok:
            raw_reason = f"raw diff_score {d1:.4f} exceeds the {RAW_MAX_WINNER_DIFF:.2f} ceiling"
        elif not raw_margin_ok:
            raw_reason = (f"raw margin {raw_margin} is below the required "
                          f"{RAW_MIN_MARGIN_RATIO:.1f}x")
        else:
            raw_reason = "raw path criteria satisfied (unexpected -- decide_winner should have accepted this)"

        net_raw_ceiling_ok = d1 < NET_RAW_CEILING
        if not net_raw_ceiling_ok:
            net_reason = (f"raw diff_score {d1:.4f} exceeds the net-path sanity ceiling of "
                          f"{NET_RAW_CEILING:.2f}, so the net fallback was not attempted")
        else:
            net_diff_ok = n1 < NET_MAX_WINNER_DIFF
            net_margin_ok = n1 == 0.0 or (n2 / n1) >= NET_MIN_MARGIN_RATIO
            if not net_diff_ok:
                net_reason = f"net diff_score {n1:.4f} exceeds the {NET_MAX_WINNER_DIFF:.2f} ceiling"
            elif not net_margin_ok:
                net_reason = (f"net margin {net_margin} is below the required "
                              f"{NET_MIN_MARGIN_RATIO:.1f}x")
            else:
                net_reason = "net path criteria satisfied (unexpected -- decide_winner should have accepted this)"

    return "\n".join([
        header, winner_line, runner_line, margin_line,
        f"  Raw path: {raw_reason}",
        f"  Net path: {net_reason}",
    ])


def decide_winner(attempts: list[MatchAttempt]) -> MatchAttempt | None:
    scored = [a for a in attempts if a.rejected_reason is None]
    if len(scored) < 2:
        return None
    scored = sorted(scored, key=lambda a: a.diff_score)
    best, runner_up = scored[0], scored[1]
    d1, d2 = best.diff_score, runner_up.diff_score

    if d1 == 0.0 and d2 == 0.0:
        return None

    raw_ok = d1 < RAW_MAX_WINNER_DIFF and (d1 == 0.0 or (d2 / d1) >= RAW_MIN_MARGIN_RATIO)
    if raw_ok:
        return best

    n1, n2 = best.detail.net_diff_score, runner_up.detail.net_diff_score
    net_ok = (d1 < NET_RAW_CEILING and n1 < NET_MAX_WINNER_DIFF
              and (n1 == 0.0 or (n2 / n1) >= NET_MIN_MARGIN_RATIO))
    if net_ok:
        return best
    return None


def find_legend_icon_match(strings: list[dict], curves: list[dict], slug: str,
                            label: str, claimed: set[Triangle] | None = None
                            ) -> tuple[LegendIcon, MatchAttempt]:
    icon, attempts = match_icon_against_page(strings, curves, slug, label, claimed=claimed)
    winner = decide_winner(attempts)
    if winner is None:
        reason = describe_decision_failure(attempts, label)
        _notify_failure(slug, reason)
        raise CheckeredFlagNotFoundError(f"{slug}: {reason}")

    logger.info("%s: %s icon matched, bbox=%s diff_score=%.4f n_triangles=%d",
                slug, label, winner.bbox, winner.diff_score, winner.n_triangles)
    return icon, winner


def find_control_line_icon(strings: list[dict], curves: list[dict], slug: str) -> tuple[LegendIcon, MatchAttempt]:
    return find_legend_icon_match(strings, curves, slug, CONTROL_LINE_LABEL)


def find_start_line_icon(strings: list[dict], curves: list[dict], slug: str) -> tuple[LegendIcon, MatchAttempt]:
    return find_legend_icon_match(strings, curves, slug, START_LINE_LABEL)


def _notify_failure(slug: str, reason: str) -> None:
    parse_alerts.report("legend_icon_match",
                        f"{slug}: {reason}. No track map was produced, refusing to guess a S/F position.",
                        log=logger)
