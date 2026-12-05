"""Weather contours."""

import math
import re
import zlib
from pathlib import Path
from xml.etree import ElementTree
from xml.etree.ElementTree import ParseError

import contourpy
import numpy as np

from app.processing import track_geometry

BANDS: tuple[tuple[str, int], ...] = (
    ("trace", -20),
    ("mist", -10),
    ("light", 0),
    ("moderate", 15),
    ("heavy", 30),
    ("very-heavy", 45),
)
BAND_LEVELS: tuple[int, ...] = tuple(lvl for _, lvl in BANDS)
_NAME_FOR = {lvl: name for name, lvl in BANDS}

SIMPLIFY_TOL = 1.5
MIN_RING_PTS = 4
MIN_RING_AREA = 16.0
CHAIKIN_ITERATIONS = 2


def dbz_from_red(red: np.ndarray) -> np.ndarray:
    """Dbz from red."""
    return (np.asarray(red) & 0x7F).astype(np.int16) - 32


def _rdp(pts: np.ndarray, tol: float) -> np.ndarray:
    """Rdp."""
    n = len(pts)
    if n < 3:
        return pts
    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j <= i + 1:
            continue
        a, b = pts[i], pts[j]
        seg = b - a
        length = math.hypot(seg[0], seg[1])
        span = pts[i + 1:j] - a
        if length == 0:
            d = np.hypot(span[:, 0], span[:, 1])
        else:
            d = np.abs(seg[0] * span[:, 1] - seg[1] * span[:, 0]) / length
        k = int(np.argmax(d))
        if d[k] > tol:
            idx = i + 1 + k
            keep[idx] = True
            stack.append((i, idx))
            stack.append((idx, j))
    return pts[keep]


def _ring_area(r: np.ndarray) -> float:
    x, y = r[:, 0], r[:, 1]
    return 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _chaikin_smooth(ring: np.ndarray, iterations: int = CHAIKIN_ITERATIONS) -> np.ndarray:
    """Chaikin smooth."""
    pts = ring
    for _ in range(iterations):
        if len(pts) < 3:
            break
        nxt = np.roll(pts, -1, axis=0)
        q = 0.75 * pts + 0.25 * nxt
        r = 0.25 * pts + 0.75 * nxt
        out = np.empty((2 * len(pts), 2))
        out[0::2] = q
        out[1::2] = r
        pts = out
    return pts


def extract_bands(dbz: np.ndarray, levels: tuple[int, ...] = BAND_LEVELS) -> list[dict]:
    """Extract bands."""
    z = dbz.astype(float)
    gen = contourpy.contour_generator(z=z, fill_type=contourpy.FillType.OuterOffset)
    bands: list[dict] = []
    for i, lvl in enumerate(levels):
        upper = float(levels[i + 1]) if i + 1 < len(levels) else float(np.inf)
        points, offsets = gen.filled(float(lvl), upper)
        polys: list[list] = []
        for pts, off in zip(points, offsets):
            rings = []
            for k in range(len(off) - 1):
                ring = pts[off[k]:off[k + 1]]
                if len(ring) < MIN_RING_PTS:
                    continue
                ring = _rdp(ring, SIMPLIFY_TOL)
                if len(ring) < MIN_RING_PTS or _ring_area(ring) < MIN_RING_AREA:
                    continue
                ring = _chaikin_smooth(ring)
                rings.append([[round(float(px), 1), round(float(py), 1)]
                              for px, py in ring])
            if rings:
                polys.append(rings)
        bands.append({"name": _NAME_FOR[lvl], "level": int(lvl), "polygons": polys})
    return bands


_COMPASS_16 = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
              "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")


def compass16(deg: float) -> str:
    """Compass16."""
    return _COMPASS_16[round((deg % 360) / 22.5) % 16]


def rain_alert(dbz: np.ndarray, geometry: dict, mist_level: int = BAND_LEVELS[0]) -> dict:
    """Rain alert."""
    h, w = dbz.shape
    mask = dbz > mist_level
    cx = geometry["circuit_frac_x"] * w
    cy = geometry["circuit_frac_y"] * h
    if not mask.any():
        return {"rain": False}
    ci = int(np.clip(round(cy), 0, h - 1))
    cj = int(np.clip(round(cx), 0, w - 1))
    ys, xs = np.nonzero(mask)
    d2 = (xs - cx) ** 2 + (ys - cy) ** 2
    near = np.nonzero(d2 <= d2.min() + 2.0)[0]
    k = int(near[np.argmax(dbz[ys[near], xs[near]])])
    dx, dy = xs[k] - cx, ys[k] - cy
    m_per_px = geometry["width_m"] / w
    bearing = math.degrees(math.atan2(dx, -dy)) % 360.0
    return {
        "rain": True,
        "over_circuit": bool(mask[ci, cj]),
        "distance_m": round(math.hypot(dx, dy) * m_per_px),
        "bearing_deg": round(bearing),
    }


def build_alert_track(centreline, corners, length_m: float, pivot, raw_units_per_meter: float,
                      north_heading_deg: float, geometry: dict) -> dict | None:
    """Build alert track."""
    if not len(centreline) or not pivot or not raw_units_per_meter or not length_m:
        return None
    raster = geometry.get("raster_px") or 1024
    k = geometry["width_m"] / raster * raw_units_per_meter
    hr = math.radians(north_heading_deg)
    cos_h, sin_h = math.cos(hr), math.sin(hr)
    pts = np.asarray(centreline, dtype=float)
    rx, ry = pts[:, 0] - pivot[0], pts[:, 1] - pivot[1]
    east = rx * cos_h - ry * sin_h
    north = rx * sin_h + ry * cos_h
    px = geometry["circuit_frac_x"] * raster + east / k
    py = geometry["circuit_frac_y"] * raster - north / k
    stations = np.linspace(0.0, float(length_m), len(pts), endpoint=False)
    return {"px": px, "py": py, "stations": stations, "length_m": float(length_m),
            "corners": [(float(st), str(label)) for st, label in corners]}


def resolve_alert_track(session_dir, geometry: dict) -> dict | None:
    import json as _json
    event_dir = Path(session_dir).parent
    pivot, _, rupm = resolve_track_geom(session_dir)
    try:
        meta = _json.loads((event_dir / "trackMetadata.json").read_text())
        centreline = meta["centreline_points_pdf"]
        length_m = float(meta["length_m"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    corners = [(m["station_m"], m["label"]) for m in meta.get("track_markers", [])
               if m.get("kind") == "corner_marker" and m.get("station_m") is not None]
    return build_alert_track(centreline, corners, length_m, pivot, rupm,
                             resolve_north_heading(session_dir), geometry)


OVER_CIRCUIT_M = 100.0


def _corner_ranges(track: dict, covered) -> str:
    n = len(track["stations"])
    length = track["length_m"]
    ordered = sorted(track["corners"], key=lambda c: c[0])
    hit = [bool(covered[int(round(st / length * n)) % n]) for st, _ in ordered]
    runs, cur = [], []
    for flag, (_, label) in zip(hit, ordered):
        if flag:
            cur.append(f"T{label}")
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return ", ".join(r[0] if len(r) == 1 else f"{r[0]}-{r[-1]}" for r in runs)


def track_alert(dbz: np.ndarray, geometry: dict, track: dict,
                floor: int = BAND_LEVELS[0]) -> dict:
    """Track alert."""
    from scipy.ndimage import distance_transform_edt
    h, w = dbz.shape
    cx = float((track["px"].min() + track["px"].max()) / 2)
    cy = float((track["py"].min() + track["py"].max()) / 2)
    radius = min(cx, w - cx, cy, h - cy)
    m_per_px = geometry["width_m"] / w
    yy, xx = np.ogrid[:h, :w]
    mask = (dbz > floor) & ((xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2)
    if radius <= 0 or not mask.any():
        return {"rain": False}
    dist, (near_y, near_x) = distance_transform_edt(~mask, return_indices=True)
    xi = np.clip(np.rint(track["px"]).astype(int), 0, w - 1)
    yi = np.clip(np.rint(track["py"]).astype(int), 0, h - 1)
    d_track = dist[yi, xi] * m_per_px
    covered = d_track < OVER_CIRCUIT_M
    k = int(np.argmin(d_track))
    near_corner = _nearest_corner(track, float(track["stations"][k]))
    out = {"rain": True, "over_circuit": bool(covered.all()),
           "search_radius_m": round(radius * m_per_px)}
    if covered.any():
        out.update(distance_m=0, bearing_deg=0)
        if not out["over_circuit"]:
            text = _corner_ranges(track, covered)
            out["over_text"] = text or (f"near {near_corner}" if near_corner else "")
    else:
        dx = float(near_x[yi[k], xi[k]]) - float(track["px"][k])
        dy = float(near_y[yi[k], xi[k]]) - float(track["py"][k])
        out.update(distance_m=round(math.hypot(dx, dy) * m_per_px),
                   bearing_deg=round(math.degrees(math.atan2(dx, -dy)) % 360.0))
    if near_corner:
        out["near_corner"] = near_corner
    return out


def _nearest_corner(track: dict, station: float) -> str | None:
    best, best_gap = None, None
    length = track["length_m"]
    for st, label in track["corners"]:
        gap = abs(st - station)
        gap = min(gap, length - gap)
        if best_gap is None or gap < best_gap:
            best, best_gap = label, gap
    return f"T{best}" if best is not None else None


def format_distance_km(distance_m: float) -> str:
    return "<1km" if distance_m < 1000 else f"{distance_m / 1000:.1f}km"


def alert_message(alert: dict) -> str:
    if not alert.get("rain"):
        return "clear"
    if alert.get("over_circuit"):
        return "Rain detected over circuit"
    if alert.get("over_text"):
        text = alert["over_text"]
        return f"Rain detected over circuit {text}" if text.startswith("near ") else f"Rain detected over {text}"
    heading = compass16(alert.get("bearing_deg", 0))
    near = alert.get("near_corner")
    d = alert.get("distance_m", 0)
    if near is None:
        return f"Rain detected {round(d / 1000, 1)}km {heading} of circuit"
    return f"Rain detected {format_distance_km(d)} {heading} of {near}"


def build_contour_json(red: np.ndarray, geometry: dict,
                       wind_direction_deg: float | None = None,
                       alert_track: dict | None = None) -> dict:
    """Build contour json."""
    dbz = dbz_from_red(red)
    geo = {k: geometry[k] for k in
           ("width_m", "circuit_frac_x", "circuit_frac_y", "zoom", "tiles")}
    geo["raster_px"] = dbz.shape[1]
    payload = {
        "geometry": geo,
        "levels": {name: lvl for name, lvl in BANDS},
        "bands": extract_bands(dbz),
        "alert": (track_alert(dbz, geometry, alert_track) if alert_track else rain_alert(dbz, geometry)),
    }
    if wind_direction_deg is not None:
        payload["wind_direction_deg"] = wind_direction_deg
    return payload


RAIN_DROP_FILL = "#a7b6c2"
RAIN_DROP_STROKE = "#7c8994"
RAIN_DROP_SHADES = ("#c7d0d7", "#a7b6c2", "#6d767e")
_ORGANIC_PLACEMENT_ATTEMPTS = 40

REFERENCE_CLIP_SIDE = 600.0

BAND_STYLE = {
    "trace":      {"tile": 240.0, "drop_w": 0.6, "drop_h": 10.0, "stroke": 0.0, "density": 12, "fall_ms": 3000},
    "mist":       {"tile": 240.0, "drop_w": 0.6, "drop_h": 10.0, "stroke": 0.0, "density": 24, "fall_ms": 3000},
    "light":      {"tile": 200.0, "drop_w": 0.6, "drop_h": 12.0, "stroke": 0.0, "density": 24, "fall_ms": 2400},
    "moderate":   {"tile": 160.0, "drop_w": 0.6, "drop_h": 12.0, "stroke": 0.0, "density": 24, "fall_ms": 1600},
    "heavy":      {"tile": 125.0, "drop_w": 0.7, "drop_h": 13.0, "stroke": 0.0, "density": 24, "fall_ms": 1000},
    "very-heavy": {"tile": 100.0, "drop_w": 0.8, "drop_h": 14.0, "stroke": 0.0, "density": 24, "fall_ms": 800},
}


def _seeded_rng(seed: int):
    """Seeded rng."""
    state = seed & 0xFFFFFFFF

    def rng() -> float:
        nonlocal state
        state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
        return state / 4294967296.0

    return rng


def _organic_drop_positions(band_name: str, count: int,
                            tile_w: float, tile_h: float
                            ) -> list[tuple[float, float, float, int]]:
    """Organic drop positions."""
    min_dist = min(tile_w, tile_h) * 0.16
    rng = _seeded_rng(zlib.crc32(band_name.encode("utf-8")))
    placed: list[tuple[float, float, float, int]] = []
    for _ in range(count):
        best = (0.0, 0.0)
        best_score = -1.0
        for _attempt in range(_ORGANIC_PLACEMENT_ATTEMPTS):
            cx, cy = rng() * tile_w, rng() * tile_h
            if not placed:
                best = (cx, cy)
                break
            min_d2 = min((cx - px) ** 2 + (cy - py) ** 2 for px, py, _, _ in placed)
            if min_d2 >= min_dist * min_dist:
                best = (cx, cy)
                break
            if min_d2 > best_score:
                best_score, best = min_d2, (cx, cy)
        scale = 0.72 + rng() * 0.56
        shade_idx = int(rng() * len(RAIN_DROP_SHADES))
        placed.append((best[0], best[1], scale, shade_idx))
    return placed


def track_raw_bbox(svg_path) -> tuple[float, float, float, float] | None:
    """Track raw bbox."""
    try:
        geo = track_geometry.parse_svg(Path(svg_path))
    except (OSError, ValueError, ParseError):
        return None
    if not geo.points:
        return None
    xs = [p[0] for p in geo.points]
    ys = [p[1] for p in geo.points]
    return (min(xs), min(ys), max(xs), max(ys))


_TRANSFORM_FUNC_RE = re.compile(
    r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(\s*([^)]*)\)")


def _parse_transform_list(transform: str) -> list[tuple[str, list[float]]]:
    """Parse transform list."""
    funcs = []
    for name, raw_args in _TRANSFORM_FUNC_RE.findall(transform):
        args = [float(a) for a in re.split(r"[\s,]+", raw_args.strip()) if a]
        funcs.append((name, args))
    return funcs


def _transform_translate(funcs: list[tuple[str, list[float]]]) -> tuple[float, float] | None:
    for name, args in funcs:
        if name == "translate" and args:
            return (args[0], args[1] if len(args) >= 2 else 0.0)
    return None


def _transform_scale(funcs: list[tuple[str, list[float]]]) -> tuple[float, float]:
    for name, args in funcs:
        if name == "scale" and args:
            return (args[0], args[1] if len(args) >= 2 else args[0])
    return (1.0, 1.0)


def _transform_rotate(funcs: list[tuple[str, list[float]]]) -> float:
    for name, args in funcs:
        if name == "rotate" and args:
            return args[0]
    return 0.0


def track_sf_anchor(svg_path) -> tuple[float, float] | None:
    """Track sf anchor."""
    try:
        root = ElementTree.parse(svg_path).getroot()
    except (OSError, ParseError):
        return None
    for el in root.iter():
        classes = (el.get("class") or "").split()
        if "start-finish" not in classes:
            continue
        funcs = _parse_transform_list(el.get("transform") or "")
        t = _transform_translate(funcs)
        if t is not None:
            return t
    return None


def resolve_track_geom(session_dir) -> tuple[
        tuple[float, float] | None,
        tuple[float, float, float, float] | None,
        float | None]:
    """Resolve track geom."""
    import json as _json
    event_dir = Path(session_dir).parent
    svg = event_dir / "trackMap.svg"
    if not svg.exists():
        return None, None, None
    try:
        piv = track_pivot(svg)
        meta = _json.loads((event_dir / "trackMetadata.json").read_text())
        vb = meta.get("viewbox")
        clip = local_clip_from_display_viewbox(svg, vb) if vb else None
        svg_to_meters = meta.get("svg_to_meters")
        raw_units_per_meter = 1.0 / float(svg_to_meters) if svg_to_meters else None
    except (OSError, ValueError, KeyError):
        return None, None, None
    return piv, clip, raw_units_per_meter


RAIN_CLIP_EXPANSION = 1.0


def expand_clip(clip, factor: float):
    if clip is None:
        return None
    x0, y0, x1, y1 = clip
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    hw, hh = (x1 - x0) / 2.0 * factor, (y1 - y0) / 2.0 * factor
    return (cx - hw, cy - hh, cx + hw, cy + hh)


def resolve_rain_geom(session_dir):
    pivot, clip, rupm = resolve_track_geom(session_dir)
    return pivot, expand_clip(clip, RAIN_CLIP_EXPANSION), rupm


def resolve_display_side(session_dir) -> float | None:
    """Resolve display side."""
    import json as _json
    try:
        meta = _json.loads((Path(session_dir).parent / "trackMetadata.json").read_text())
        vb = meta["viewbox"]
        side = max(float(vb["width"]), float(vb["height"]))
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return None
    return side if side > 0 else None


def resolve_fall_rotation(session_dir) -> float | None:
    """Resolve fall rotation."""
    svg = Path(session_dir).parent / "trackMap.svg"
    transform = _track_group_transform(svg) if svg.exists() else None
    if transform is None:
        return None
    _, _, _, sy, deg = transform
    if sy >= 0:
        return -deg
    return 180.0 - deg


def resolve_north_heading(session_dir) -> float:
    """Resolve north heading."""
    import json as _json
    try:
        meta = _json.loads((Path(session_dir).parent / "trackMetadata.json").read_text())
        return float(meta.get("north_heading_deg") or 0.0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


def track_pivot(svg_path) -> tuple[float, float] | None:
    """Track pivot."""
    sf = track_sf_anchor(svg_path)
    if sf is not None:
        return sf
    bbox = track_raw_bbox(svg_path)
    if bbox is None:
        return None
    minx, miny, maxx, maxy = bbox
    return ((minx + maxx) / 2.0, (miny + maxy) / 2.0)


def _track_group_transform(svg_path) -> tuple[float, float, float, float, float] | None:
    """Track group transform."""
    try:
        root = ElementTree.parse(svg_path).getroot()
    except (OSError, ParseError):
        return None
    ns = "{http://www.w3.org/2000/svg}"
    for el in root.iter(f"{ns}g"):
        classes = (el.get("class") or "").split()
        if "track" not in classes:
            continue
        transform = el.get("transform") or ""
        if not transform:
            continue
        funcs = _parse_transform_list(transform)
        tx, ty = _transform_translate(funcs) or (0.0, 0.0)
        sx, sy = _transform_scale(funcs)
        deg = _transform_rotate(funcs)
        return (tx, ty, sx, sy, deg)
    return None


def local_clip_from_display_viewbox(
        svg_path, viewbox: dict) -> tuple[float, float, float, float] | None:
    """Local clip from display viewbox."""
    transform = _track_group_transform(svg_path)
    if transform is None:
        return None
    tx, ty, sx, sy, deg = transform
    theta = math.radians(deg)
    cos_t, sin_t = math.cos(theta), math.sin(theta)

    def inverse(X: float, Y: float) -> tuple[float, float]:
        x2, y2 = (X - tx) / sx, (Y - ty) / sy
        return x2 * cos_t + y2 * sin_t, -x2 * sin_t + y2 * cos_t

    cx = viewbox["x"] + viewbox["width"] / 2.0
    cy = viewbox["y"] + viewbox["height"] / 2.0
    half = max(viewbox["width"], viewbox["height"]) / 2.0
    corners = [inverse(X, Y) for X, Y in (
        (cx - half, cy - half), (cx + half, cy - half),
        (cx + half, cy + half), (cx - half, cy + half))]
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def coverage_square(bbox: tuple[float, float, float, float],
                    margin: float = 0.10) -> tuple[float, float, float, float]:
    """Coverage square."""
    minx, miny, maxx, maxy = bbox
    cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
    half = max(maxx - minx, maxy - miny) * (1.0 + 2.0 * margin) / 2.0
    return (cx - half, cy - half, cx + half, cy + half)


def _clip_ring(ring: list[tuple[float, float]],
               xmin: float, ymin: float, xmax: float, ymax: float
               ) -> list[tuple[float, float]]:
    """Clip ring."""
    def _edge(poly, inside, xsect):
        out = []
        for i in range(len(poly)):
            cur, prv = poly[i], poly[i - 1]
            cin, pin = inside(cur), inside(prv)
            if cin:
                if not pin:
                    out.append(xsect(prv, cur))
                out.append(cur)
            elif pin:
                out.append(xsect(prv, cur))
        return out

    poly = ring
    poly = _edge(poly, lambda p: p[0] >= xmin,
                 lambda a, b: (xmin, a[1] + (b[1] - a[1]) * (xmin - a[0]) / (b[0] - a[0])))
    if poly:
        poly = _edge(poly, lambda p: p[0] <= xmax,
                     lambda a, b: (xmax, a[1] + (b[1] - a[1]) * (xmax - a[0]) / (b[0] - a[0])))
    if poly:
        poly = _edge(poly, lambda p: p[1] >= ymin,
                     lambda a, b: (a[0] + (b[0] - a[0]) * (ymin - a[1]) / (b[1] - a[1]), ymin))
    if poly:
        poly = _edge(poly, lambda p: p[1] <= ymax,
                     lambda a, b: (a[0] + (b[0] - a[0]) * (ymax - a[1]) / (b[1] - a[1]), ymax))
    return poly


_FALL_MAX_CELLS = 3
RAIN_DROP_SIZE = 1.5


def _fall_lattice_step(drop_rot: float) -> tuple[int, int]:
    theta = math.radians(round(drop_rot))
    axis = (-math.sin(theta), math.cos(theta))
    best, best_key = (0, 1), None
    for a in range(-_FALL_MAX_CELLS, _FALL_MAX_CELLS + 1):
        for b in range(-_FALL_MAX_CELLS, _FALL_MAX_CELLS + 1):
            if a == 0 and b == 0:
                continue
            norm = math.hypot(a, b)
            cos = (a * axis[0] + b * axis[1]) / norm
            key = (round(-cos, 6), norm)
            if best_key is None or key < best_key:
                best, best_key = (a, b), key
    return best


def _drop_streak_path(drop_w: float, drop_h: float) -> str:
    """Drop streak path."""
    s = lambda v: f"{v:.2f}"
    return (f"M0,0 C{s(-0.75 * drop_w)},{s(0.35 * drop_h)} {s(-0.75 * drop_w)},{s(0.825 * drop_h)} "
            f"0,{s(drop_h)} "
            f"C{s(0.75 * drop_w)},{s(0.825 * drop_h)} {s(0.75 * drop_w)},{s(0.35 * drop_h)} 0,0 Z")


def contours_to_track_svg(payload: dict, pivot: tuple[float, float],
                          raw_units_per_meter: float,
                          clip: tuple[float, float, float, float] | None = None,
                          north_heading_deg: float = 0.0,
                          display_side: float | None = None,
                          fall_rotation_deg: float | None = None) -> str:
    """Contours to track svg."""
    geo = payload["geometry"]
    raster_px = geo["raster_px"]
    k = (geo["width_m"] / raster_px) * raw_units_per_meter
    fx0, fy0 = geo["circuit_frac_x"] * raster_px, geo["circuit_frac_y"] * raster_px
    pvx, pvy = pivot
    hr = math.radians(north_heading_deg)
    cos_h, sin_h = math.cos(hr), math.sin(hr)

    def to_raw(x, y):
        d_east = (x - fx0) * k
        d_north = -(y - fy0) * k
        return (pvx + d_east * cos_h + d_north * sin_h,
                pvy - d_east * sin_h + d_north * cos_h)

    if clip is None:
        clip = (pvx - 300.0, pvy - 300.0, pvx + 300.0, pvy + 300.0)
    clip_x0, clip_y0, clip_x1, clip_y1 = clip
    clip_w = clip_x1 - clip_x0
    clip_h = clip_y1 - clip_y0
    scale_f = (display_side or clip_w) / REFERENCE_CLIP_SIDE

    wind_from_deg = payload.get("wind_direction_deg")
    alert = payload.get("alert") or {}
    if wind_from_deg is not None:
        wind_to = (wind_from_deg + 180) % 360
    else:
        wind_to = (alert.get("bearing_deg", 0) + 180) % 360 if alert.get("rain") else 0
    drop_rot = -(wind_to + north_heading_deg)

    defs = ""
    body = ""
    for band in payload.get("bands", []):
        name = band["name"]
        if not band.get("polygons"):
            continue
        style = BAND_STYLE.get(name)
        if style is None:
            continue

        d = ""
        bx0 = by0 = bx1 = by1 = None
        for rings in band["polygons"]:
            for ring in rings:
                raw = [to_raw(x, y) for x, y in ring]
                raw = _clip_ring(raw, *clip)
                if len(raw) >= 3:
                    d += "M" + "L".join(f"{px:.0f},{py:.0f}" for px, py in raw) + "Z"
                    xs = [px for px, _ in raw]
                    ys = [py for _, py in raw]
                    bx0 = min(xs) if bx0 is None else min(bx0, min(xs))
                    by0 = min(ys) if by0 is None else min(by0, min(ys))
                    bx1 = max(xs) if bx1 is None else max(bx1, max(xs))
                    by1 = max(ys) if by1 is None else max(by1, max(ys))
        if not d:
            continue

        tile_w = tile_h = style["tile"] * scale_f
        streak = _drop_streak_path(style["drop_w"] * scale_f * RAIN_DROP_SIZE, style["drop_h"] * scale_f * RAIN_DROP_SIZE)
        stroke_attr = (f' stroke="{RAIN_DROP_STROKE}" stroke-width="{style["stroke"]}"'
                       if style["stroke"] > 0 else "")
        positions = _organic_drop_positions(name, style["density"], tile_w, tile_h)

        if fall_rotation_deg is None:
            step_a, step_b = _fall_lattice_step(drop_rot)
            margin = max(abs(step_a), abs(step_b))
            origin_col = math.floor((bx0 - clip_x0) / tile_w) - margin
            origin_row = math.floor((by0 - clip_y0) / tile_h) - margin
            cols = math.ceil((bx1 - bx0) / tile_w) + 2 * margin
            rows = math.ceil((by1 - by0) / tile_h) + 2 * margin
            fall_ms = round(style["fall_ms"] * math.hypot(step_a, step_b))
            drop_group = "".join(
                f'<g transform="translate({x:.1f},{y:.1f}) rotate({drop_rot:.0f}) scale({scale:.3f})">'
                f'<path d="{streak}" fill="{RAIN_DROP_SHADES[shade_idx]}" fill-opacity="0.9"{stroke_attr}/></g>'
                for x, y, scale, shade_idx in positions
            )
            cells = "".join(
                f'<g transform="translate({clip_x0 + rx * tile_w:.0f},{clip_y0 + ry * tile_h:.0f})">'
                f'{drop_group}</g>'
                for ry in range(origin_row, origin_row + rows)
                for rx in range(origin_col, origin_col + cols)
            )
            frame_open = frame_close = ""
            to_xy = f"{step_a * tile_w:.0f},{step_b * tile_h:.0f}"
        else:
            centre_x, centre_y = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
            reach = math.hypot(bx1 - bx0, by1 - by0) / 2.0
            half_cells = math.ceil((reach + tile_w) / tile_w)
            fall_ms = style["fall_ms"]
            drop_group = "".join(
                f'<g transform="translate({x:.1f},{y:.1f}) scale({scale:.3f})">'
                f'<path d="{streak}" fill="{RAIN_DROP_SHADES[shade_idx]}" fill-opacity="0.9"{stroke_attr}/></g>'
                for x, y, scale, shade_idx in positions
            )
            cells = "".join(
                f'<g transform="translate({centre_x + rx * tile_w:.0f},{centre_y + ry * tile_h:.0f})">'
                f'{drop_group}</g>'
                for ry in range(-half_cells, half_cells)
                for rx in range(-half_cells, half_cells)
            )
            frame_open = f'<g transform="rotate({fall_rotation_deg:.2f} {centre_x:.0f} {centre_y:.0f})">'
            frame_close = "</g>"
            to_xy = f"0,{tile_h:.0f}"

        clip_id = f"rainclip-{name}"
        defs += f'<clipPath id="{clip_id}"><path d="{d}" fill-rule="evenodd"/></clipPath>'
        body += (
            f'<g clip-path="url(#{clip_id})">{frame_open}<g>{cells}'
            f'<animateTransform attributeName="transform" type="translate" '
            f'from="0,0" to="{to_xy}" dur="{fall_ms}ms" '
            f'repeatCount="indefinite"/></g>{frame_close}</g>'
        )

    return f"<defs>{defs}</defs>{body}"
