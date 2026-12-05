"""Build."""
from __future__ import annotations

import math
import re

import numpy as np

from app.services.circuit_geo import valid_sf_geo
from app.trackmap_core.geometry import (
    Centreline,
    _content_bbox,
    _min_bounding_box,
    _pit_straight_angle_deg,
    _rotate_points,
)
from app.trackmap_core.loop import provisional_metres, ribbon_loop
from app.trackmap_core.page import read_page_geometry
from app.trackmap_core.render import (
    build_groups,
    svg_document,
    track_markers,
    turning_direction,
)
from app.trackmap_core.resample import DS_GRID_M, resample_arc
from app.trackmap_core.triangles import is_black_centerline_triangle, mode_altitude

SEAM_TOLERANCE_M = 5.0
LENGTH_RANGE_M = (1000.0, 12000.0)
M_PER_PT_RANGE = (0.1, 20.0)
LENGTH_TOLERANCE = 0.1
MAX_ANGLE_DEG = 360.0
MAX_COORDINATE = 100_000.0
MAX_PAGE = 100
MAX_TRIANGLES = 20_000
MAX_MARKERS = 100
MAX_URL_CHARS = 2048
_LABEL = re.compile(r"[0-9]{1,3}[A-Za-z]?")


def _number(value, low: float, high: float, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        raise ValueError(f"{name} {value!r:.40} is not a number from {low} to {high}")


def _integer(value, low: int, high: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} {value!r:.40} is not an integer from {low} to {high}")


def _point(value, name: str) -> None:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{name} is not a pair of numbers")
    for part in value:
        _number(part, -MAX_COORDINATE, MAX_COORDINATE, name)


def _items(value, name: str) -> list:
    if not isinstance(value, list) or len(value) > MAX_MARKERS or not all(isinstance(v, dict) for v in value):
        raise ValueError(f"{name} is not a list of at most {MAX_MARKERS} entries")
    return value


def _check_triangles(ranges) -> None:
    if not isinstance(ranges, list) or not 0 < len(ranges) <= MAX_TRIANGLES:
        raise ValueError("triangle ranges missing or too many")
    chosen: set = set()
    for pair in ranges:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("triangle range is not a pair")
        for end in pair:
            _integer(end, 0, 10 ** 7, "triangle index")
        first, last = pair
        if not 0 <= last - first < MAX_TRIANGLES - len(chosen):
            raise ValueError(f"triangle range {first}..{last} is reversed or over {MAX_TRIANGLES} triangles")
        span = range(first, last + 1)
        if not chosen.isdisjoint(span):
            raise ValueError("triangle ranges overlap")
        chosen.update(span)


def validate_track_data(source: dict, sectors: dict, corners: dict) -> None:
    """Validate track data."""
    if not isinstance(source.get("url"), str) or len(source["url"]) > MAX_URL_CHARS:
        raise ValueError("track document URL missing or too long")
    _integer(source.get("page"), 0, MAX_PAGE, "page")
    _check_triangles(source.get("triangles"))
    _integer(source.get("first_index"), 0, int(LENGTH_RANGE_M[1]) * 2, "first point index")
    _point(source.get("sf_pt"), "S/F point")
    _number(source.get("length_m"), *LENGTH_RANGE_M, "length_m")
    _number(source.get("m_per_pt"), *M_PER_PT_RANGE, "m_per_pt")
    _number(source.get("rotation_deg"), -MAX_ANGLE_DEG, MAX_ANGLE_DEG, "rotation_deg")
    if source.get("north_heading_deg") is not None:
        _number(source["north_heading_deg"], -MAX_ANGLE_DEG, MAX_ANGLE_DEG, "north_heading_deg")
    labelled = _items(sectors.get("marshal"), "marshal") + _items(corners.get("corners"), "corners")
    for item in labelled:
        _point(item.get("xy"), "marker position")
        _point(item.get("label_xy"), "label position")
        label = item.get("label")
        if not isinstance(label, str) or not _LABEL.fullmatch(label):
            raise ValueError(f"marker label {label!r:.40} is not a number")


def _ribbon_triangles(pdf_path: str, page: int, ranges: list) -> list:
    black = [c for c in read_page_geometry(pdf_path, page) if is_black_centerline_triangle(c)]
    chosen = []
    for first, last in ranges:
        if not 0 <= first <= last < len(black):
            raise ValueError(f"triangle range {first}..{last} outside the page's {len(black)}")
        chosen.extend(black[first:last + 1])
    return [tuple(tuple(map(float, v)) for v in c["pts"]) for c in chosen]


def extract_line(pdf_path: str, source: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Extract line."""
    tris = _ribbon_triangles(pdf_path, int(source["page"]), source["triangles"])
    loop, _info, outer, inner = ribbon_loop(
        tris, float(mode_altitude(tris)), "track", bool(source["suzuka"]))
    points, _ = provisional_metres(loop, float(source["length_m"]))
    if source["reversed"]:
        points = points[::-1]
    first = int(source["first_index"])
    if not 0 <= first < len(points):
        raise ValueError(f"first point index {first} outside the {len(points)} extracted points")
    mpp = float(source["m_per_pt"])
    sf = np.array(source["sf_pt"], dtype=float) * mpp
    ordered = np.roll(points, -first, axis=0) * mpp
    stated = float(source["length_m"])
    drawn = float(np.linalg.norm(np.diff(np.vstack([ordered, ordered[:1]]), axis=0), axis=1).sum())
    if not abs(drawn - stated) <= LENGTH_TOLERANCE * stated:
        raise ValueError(f"line length {drawn:.0f} m does not match the stated length {stated:.0f} m")
    gap = float(np.linalg.norm(ordered[0] - sf))
    if not gap <= SEAM_TOLERANCE_M:
        raise ValueError(f"first point is {gap:.1f} m from the S/F line, the extraction does not match")
    if gap < 1e-6:
        ordered = ordered[1:]
    return resample_arc(np.vstack([sf, ordered]), DS_GRID_M), outer, inner


def _xy(item: dict, key: str = "xy") -> np.ndarray:
    return np.array(item[key], dtype=float)


def _features(sf_xy: np.ndarray, sectors: dict, corners: dict) -> dict:
    def labelled(items):
        return [{"label": str(m["label"]), "xy": _xy(m), "raw": _xy(m, "label_xy")} for m in items]

    return {"sf_xy": sf_xy, "lights": labelled(sectors["marshal"]), "corners": labelled(corners["corners"]),
            "markers": {}, "overtake": {}, "zones": {"normalGrip": [], "lowGrip": []}}


def build_from_track_data(pdf_path: str, source: dict, sectors: dict, corners: dict) -> tuple[str, dict]:
    validate_track_data(source, sectors, corners)
    line, outer, inner = extract_line(pdf_path, source)
    mpp = float(source["m_per_pt"])
    cl = Centreline(line)
    features = _features(cl.pts[0], sectors, corners)
    outline = {name: [{"x": float(x), "y": float(y)} for x, y in side]
               for name, side in (("outer", outer), ("inner", inner))}
    groups, _counts, _stats = build_groups({"trackOutline": outline}, cl, features, mpp)
    rotation = float(source["rotation_deg"])
    bbox = _content_bbox(_rotate_points(cl.pts, rotation))
    box = _min_bounding_box(cl.pts)
    pit_angle = _pit_straight_angle_deg(cl, features["sf_xy"])
    markers, _zones = track_markers(cl, features, mpp)
    metadata = {
        "source": str(source["url"]).rsplit("/", 1)[-1],
        "length_m": float(source["length_m"]),
        "sf_geo": valid_sf_geo(source.get("sf_geo")),
        "svg_to_meters": 1.0,
        "centreline_points_pdf": cl.pts.tolist(),
        "track_centreline_point_count": len(cl.pts),
        "direction": turning_direction(cl.pts),
        "north_heading_deg": source.get("north_heading_deg"),
        "rotation_deg": rotation,
        "pit_straight_angle_deg": round(((pit_angle + rotation + 90.0) % 180.0) - 90.0, 2),
        "viewbox": {"x": bbox[0], "y": bbox[1], "width": bbox[2] - bbox[0], "height": bbox[3] - bbox[1]},
        "rotated_bounding_box": {"angle_deg": round(box["angle_deg"], 2),
                                 "width": round(box["width"], 4), "height": round(box["height"], 4)},
        "corner_count": len(features["corners"]),
        "track_markers": markers,
    }
    return svg_document(groups, bbox, rotation), metadata
