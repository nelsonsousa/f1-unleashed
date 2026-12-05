"""Geometry."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

from app.config import DATA_DIR
from app.trackmap_core.hull import convex_hull


def _closed_loop_stations(pts: np.ndarray):
    seg_vec = np.roll(pts, -1, axis=0) - pts
    seg_len = np.hypot(seg_vec[:, 0], seg_vec[:, 1])
    station = np.concatenate([[0.0], np.cumsum(seg_len)])[:-1]
    return station, seg_len, float(seg_len.sum())


def _nearest_point_on_closed_loop(pts: np.ndarray, target: np.ndarray):
    n = len(pts)
    a = pts
    b = np.roll(pts, -1, axis=0)
    ab = b - a
    denom = (ab * ab).sum(1)
    t = np.clip(((target - a) * ab).sum(1) / np.maximum(denom, 1e-12), 0.0, 1.0)
    proj = a + t[:, None] * ab
    d = np.hypot(*(target - proj).T)
    i = int(np.argmin(d))
    return i, float(t[i]), proj[i], float(d[i])


_WARM_START_MAX_DIST = 120.0

_PROJECT_BATCH_MAX = 1000


def _nearest_point_windowed(pts: np.ndarray, target: np.ndarray, hint_index: int, window: int):
    n = len(pts)
    span = min(2 * window + 2, n)
    idxs = (hint_index - window + np.arange(span)) % n
    local = pts[idxs]
    a = local[:-1]
    b = local[1:]
    ab = b - a
    denom = (ab * ab).sum(1)
    t = np.clip(((target - a) * ab).sum(1) / np.maximum(denom, 1e-12), 0.0, 1.0)
    proj = a + t[:, None] * ab
    d = np.hypot(*(target - proj).T)
    j = int(np.argmin(d))
    return int(idxs[j]), float(t[j]), proj[j], float(d[j])


def _turn_deg(p0: np.ndarray, p1: np.ndarray, p2: np.ndarray) -> float:
    v1, v2 = p1 - p0, p2 - p1
    n1, n2 = np.linalg.norm(v1), np.linalg.norm(v2)
    if n1 < 1e-9 or n2 < 1e-9:
        return 0.0
    cosv = np.clip(np.dot(v1, v2) / (n1 * n2), -1.0, 1.0)
    return float(np.degrees(np.arccos(cosv)))


def _pit_straight_angle_deg(cl: "Centreline", sf_xy) -> float:
    target = np.array(sf_xy, dtype=float)
    i, _t, _proj, _dist = _nearest_point_on_closed_loop(cl.pts, target)
    n = cl.n
    tol_deg = 3.0

    hi = i
    while hi - i < n:
        a, b, c = cl.pts[(hi - 1) % n], cl.pts[hi % n], cl.pts[(hi + 1) % n]
        if _turn_deg(a, b, c) > tol_deg:
            break
        hi += 1

    lo = i
    while i - lo < n:
        a, b, c = cl.pts[(lo - 2) % n], cl.pts[(lo - 1) % n], cl.pts[lo % n]
        if _turn_deg(a, b, c) > tol_deg:
            break
        lo -= 1

    p_start, p_end = cl.pts[lo % n], cl.pts[hi % n]
    direction = p_end - p_start
    angle = math.degrees(math.atan2(direction[1], direction[0]))
    return ((angle + 90.0) % 180.0) - 90.0


def _min_bounding_box(points: np.ndarray) -> dict:
    hull = convex_hull(points)
    n = len(hull)
    if n < 2:
        extent = points.max(axis=0) - points.min(axis=0) if len(points) else np.zeros(2)
        w, h = sorted(extent, reverse=True) if len(points) else (0.0, 0.0)
        return {"angle_deg": 0.0, "width": float(w), "height": float(h)}

    best = None
    for i in range(n):
        p1, p2 = hull[i], hull[(i + 1) % n]
        edge = p2 - p1
        if np.hypot(*edge) < 1e-9:
            continue
        angle = math.atan2(edge[1], edge[0])
        c, s = math.cos(-angle), math.sin(-angle)
        rot = np.array([[c, -s], [s, c]])
        rotated = hull @ rot.T
        w, h = (rotated.max(axis=0) - rotated.min(axis=0))
        area = float(w * h)
        if best is None or area < best["area"]:
            best = {"area": area, "angle": angle, "w": float(w), "h": float(h)}

    angle_deg = math.degrees(best["angle"])
    width, height = best["w"], best["h"]
    if height > width:
        width, height = height, width
        angle_deg += 90.0
    angle_deg = ((angle_deg + 90.0) % 180.0) - 90.0
    return {"angle_deg": angle_deg, "width": width, "height": height}


def _rotate_points(pts: np.ndarray, angle_deg: float) -> np.ndarray:
    theta = math.radians(angle_deg)
    c, s = math.cos(theta), math.sin(theta)
    x = pts[:, 0] * c - pts[:, 1] * s
    y = pts[:, 0] * s + pts[:, 1] * c
    return np.column_stack([x, y])


def _choose_rotation_deg(cl: "Centreline", sf_xy) -> float:
    ideal = _min_bounding_box(cl.pts)
    ideal_area = ideal["width"] * ideal["height"]
    ideal_rotation = -ideal["angle_deg"]
    if ideal_area <= 0:
        return ideal_rotation

    def area_at(angle_deg: float) -> float:
        rotated = _rotate_points(cl.pts, angle_deg)
        extent = rotated.max(axis=0) - rotated.min(axis=0)
        return float(extent[0] * extent[1])

    sf_angle = _pit_straight_angle_deg(cl, sf_xy)
    candidates = [-sf_angle, -sf_angle + 90.0, 30.0, 60.0, 120.0, 150.0]
    for angle in candidates:
        if area_at(angle) <= 1.10 * ideal_area:
            return angle
    return ideal_rotation


TURN_EPS = 0.05
NORTH_TIE_SIN = math.sin(math.radians(5.0))


def choose_orientation(*, w0: float, h0: float, r0: float, north_heading) -> dict:
    turned = h0 > (1.0 + TURN_EPS) * w0
    if not turned:
        return {"rotationDeg": r0, "rotation_deg": r0, "turned": False, "quarter": 0}
    quarter = _preferred_quarter(r0, north_heading)
    rotation = r0 + quarter
    return {"rotationDeg": rotation, "rotation_deg": rotation, "turned": True, "quarter": quarter}


def _preferred_quarter(r0: float, north_heading) -> int:
    if north_heading is None:
        return 90
    side = math.sin(math.radians((north_heading - r0) % 360.0))
    if abs(side) < NORTH_TIE_SIN:
        return 90
    return 90 if side > 0 else -90


def _circumcircle(p1: np.ndarray, p2: np.ndarray, p3: np.ndarray):
    ax, ay = p1
    bx, by = p2
    cx, cy = p3
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return None, None
    ux = ((ax ** 2 + ay ** 2) * (by - cy) + (bx ** 2 + by ** 2) * (cy - ay)
          + (cx ** 2 + cy ** 2) * (ay - by)) / d
    uy = ((ax ** 2 + ay ** 2) * (cx - bx) + (bx ** 2 + by ** 2) * (ax - cx)
          + (cx ** 2 + cy ** 2) * (bx - ax)) / d
    centre = np.array([ux, uy])
    return centre, float(np.linalg.norm(p1 - centre))


class Centreline:
    def __init__(self, points_pdf: list | np.ndarray):
        self.pts = np.array(points_pdf, dtype=float)
        self.n = len(self.pts)
        self.station, self.seg_len, self.length = _closed_loop_stations(self.pts)

    def project(self, target_xy, hint_index: int | None = None, window: int = 40) -> dict:
        target = np.array(target_xy, dtype=float)
        i = t = proj_lin = dist = None
        if hint_index is not None and self.n > 2 * window + 2:
            i, t, proj_lin, dist = _nearest_point_windowed(self.pts, target, hint_index, window)
            if dist > _WARM_START_MAX_DIST:
                i = None
        if i is None:
            i, t, proj_lin, dist = _nearest_point_on_closed_loop(self.pts, target)
        n = self.n
        B, A = self.pts[i], self.pts[(i + 1) % n]
        BB, AA = self.pts[(i - 1) % n], self.pts[(i + 2) % n]
        station = self.station[i] + t * self.seg_len[i]
        tangent = (A - B) / max(float(np.linalg.norm(A - B)), 1e-12)

        dev1 = _turn_deg(BB, B, A)
        dev2 = _turn_deg(B, A, AA)
        if dev1 <= 1.0 and dev2 <= 1.0:
            return {"xy": proj_lin, "station": station, "tangent": tangent,
                    "method": "linear", "suspicious": False, "index": i}

        centre, radius = _circumcircle(BB, B, A)
        if centre is None or radius <= 1e-9:
            return {"xy": proj_lin, "station": station, "tangent": tangent,
                    "method": "linear-degenerate-circle", "suspicious": False, "index": i}
        d = target - centre
        dn = d / max(float(np.linalg.norm(d)), 1e-12)
        candidate = centre + dn * radius
        deviation = float(np.hypot(*(candidate - proj_lin)))
        local_scale = max(self.seg_len[i], self.seg_len[(i - 1) % n], 1e-6)
        suspicious = deviation > 5.0 * local_scale
        return {"xy": proj_lin if suspicious else candidate, "station": station,
                "tangent": tangent, "method": "circle-fit",
                "suspicious": suspicious, "deviation_pt": deviation, "index": i}

    def project_batch(self, targets_xy) -> list[dict]:
        """Project batch."""
        targets = np.asarray(targets_xy, dtype=float)
        if targets.ndim == 1:
            targets = targets[None, :]
        T = len(targets)
        if T == 0:
            return []
        if T > _PROJECT_BATCH_MAX:
            return [self.project(targets[k]) for k in range(T)]

        n = self.n
        a = self.pts
        b = np.roll(self.pts, -1, axis=0)
        ab = b - a
        denom = (ab * ab).sum(1)

        diff = targets[:, None, :] - a[None, :, :]
        t = np.clip((diff * ab[None, :, :]).sum(-1) / np.maximum(denom[None, :], 1e-12), 0.0, 1.0)
        proj = a[None, :, :] + t[:, :, None] * ab[None, :, :]
        d = np.hypot(targets[:, None, 0] - proj[:, :, 0], targets[:, None, 1] - proj[:, :, 1])
        idx = np.argmin(d, axis=1)
        rows = np.arange(T)
        t_sel = t[rows, idx]
        proj_sel = proj[rows, idx]

        results = []
        for k in range(T):
            i = int(idx[k])
            target = targets[k]
            t_k = float(t_sel[k])
            proj_lin = proj_sel[k]
            B, A = self.pts[i], self.pts[(i + 1) % n]
            BB, AA = self.pts[(i - 1) % n], self.pts[(i + 2) % n]
            station = self.station[i] + t_k * self.seg_len[i]
            tangent = (A - B) / max(float(np.linalg.norm(A - B)), 1e-12)

            dev1 = _turn_deg(BB, B, A)
            dev2 = _turn_deg(B, A, AA)
            if dev1 <= 1.0 and dev2 <= 1.0:
                results.append({"xy": proj_lin, "station": station, "tangent": tangent,
                                 "method": "linear", "suspicious": False, "index": i})
                continue

            centre, radius = _circumcircle(BB, B, A)
            if centre is None or radius <= 1e-9:
                results.append({"xy": proj_lin, "station": station, "tangent": tangent,
                                 "method": "linear-degenerate-circle", "suspicious": False, "index": i})
                continue
            dv = target - centre
            dn = dv / max(float(np.linalg.norm(dv)), 1e-12)
            candidate = centre + dn * radius
            deviation = float(np.hypot(*(candidate - proj_lin)))
            local_scale = max(self.seg_len[i], self.seg_len[(i - 1) % n], 1e-6)
            suspicious = deviation > 5.0 * local_scale
            results.append({"xy": proj_lin if suspicious else candidate, "station": station,
                             "tangent": tangent, "method": "circle-fit",
                             "suspicious": suspicious, "deviation_pt": deviation, "index": i})
        return results

    def arc(self, s0: float, p0: np.ndarray, s1: float, p1: np.ndarray) -> list:
        if s1 >= s0:
            idx = [k for k in range(self.n) if s0 < self.station[k] < s1]
        else:
            idx = ([k for k in range(self.n) if self.station[k] > s0]
                   + [k for k in range(self.n) if self.station[k] < s1])
        return [p0] + [self.pts[k] for k in idx] + [p1]


_CORNER_LABEL_RE = re.compile(r"(\d+(?:\.\d+)?)([A-Za-z]*)")


def _corner_label_sort_key(label: str) -> tuple[float, str]:
    m = _CORNER_LABEL_RE.search(label or "")
    if not m:
        return (0.0, "")
    return (float(m.group(1)), m.group(2).upper())


def _fmt(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") if "." in f"{v:.4f}" else f"{v:.4f}"


def _path_d(points: list) -> str:
    pts = [np.asarray(p, dtype=float) for p in points]
    if not pts:
        return ""
    parts = [f"M {_fmt(pts[0][0])} {_fmt(pts[0][1])}"]
    for p in pts[1:]:
        parts.append(f"L {_fmt(p[0])} {_fmt(p[1])}")
    return " ".join(parts)


def _closed_path_d(points: list) -> str:
    return _path_d(points) + " Z"


def _attr(value) -> str:
    return escape(str(value), {'"': "&quot;"})


def _path_el(d: str, classes: str, data: dict | None = None) -> str:
    attrs = [f'class="{classes}"', f'd="{d}"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f"<path {' '.join(attrs)} />"


def _marker_el(xy, classes: str, data: dict | None = None) -> str:
    x, y = float(xy[0]), float(xy[1])
    attrs = [f'class="{classes}"', f'cx="{_fmt(x)}"', f'cy="{_fmt(y)}"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f"<circle {' '.join(attrs)} />"


def _rect_center_el(xy, classes: str, data: dict | None = None) -> str:
    x, y = float(xy[0]), float(xy[1])
    attrs = [f'class="{classes}"', f'transform="translate({_fmt(x)}, {_fmt(y)})"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f"<rect {' '.join(attrs)} />"


def _rect_line_el(xy, tangent_xy, classes: str, data: dict | None = None) -> str:
    x, y = float(xy[0]), float(xy[1])
    tx, ty = float(tangent_xy[0]), float(tangent_xy[1])
    norm = max(float(np.hypot(tx, ty)), 1e-9)
    tx, ty = tx / norm, ty / norm
    perp_x, perp_y = -ty, tx
    angle = float(np.degrees(np.arctan2(perp_y, perp_x)))
    attrs = [f'class="{classes}"',
             f'transform="translate({_fmt(x)}, {_fmt(y)}) rotate({_fmt(angle)})"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f"<rect {' '.join(attrs)} />"


def _text_el(xy, text: str, classes: str, data: dict | None = None) -> str:
    x, y = float(xy[0]), float(xy[1])
    attrs = [f'class="{classes}"', f'x="{_fmt(x)}"', f'y="{_fmt(y)}"',
             f'transform="translate({_fmt(x)}, {_fmt(y)}) scale(1, -1) translate({_fmt(-x)}, {_fmt(-y)})"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f'<text {" ".join(attrs)}>{escape(text)}</text>'


def _offset_style(on_track_xy, raw_xy) -> str:
    mx, my = float(on_track_xy[0]), float(on_track_xy[1])
    rx, ry = float(raw_xy[0]), float(raw_xy[1])
    dx, dy = rx - mx, ry - my
    norm = max(float(np.hypot(dx, dy)), 1e-9)
    dx, dy = dx / norm, dy / norm
    return f"--mx:{_fmt(mx)}px; --my:{_fmt(my)}px; --dx:{_fmt(dx)}; --dy:{_fmt(dy)}"


def _offset_marker_el(on_track_xy, raw_xy, classes: str, data: dict | None = None) -> str:
    attrs = [f'class="{classes}"', f'style="{_offset_style(on_track_xy, raw_xy)}"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f"<circle {' '.join(attrs)} />"


def _offset_rect_el(on_track_xy, raw_xy, classes: str, data: dict | None = None) -> str:
    attrs = [f'class="{classes}"', f'style="{_offset_style(on_track_xy, raw_xy)}"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f"<rect {' '.join(attrs)} />"


def _offset_text_el(on_track_xy, raw_xy, text: str, classes: str, data: dict | None = None) -> str:
    attrs = [f'class="{classes}"', f'style="{_offset_style(on_track_xy, raw_xy)}"']
    for k, v in (data or {}).items():
        attrs.append(f'{k}="{_attr(v)}"')
    return f'<text {" ".join(attrs)}>{escape(text)}</text>'


def _build_marshal_sectors(cl: Centreline, sf_xy, marshal_lights: list):
    boundaries = [{"station": 0.0, "xy": sf_xy, "label": None, "kind": "sf"}]
    for m in marshal_lights:
        proj = cl.project(m["pdf_xy"])
        boundaries.append({"station": proj["station"], "xy": proj["xy"],
                            "label": m["label"], "kind": "light"})
    boundaries.sort(key=lambda b: b["station"])
    n = len(boundaries)
    last_light_label = next((b["label"] for b in reversed(boundaries) if b["kind"] == "light"), None)

    segments = []
    for k in range(n):
        start = boundaries[k]
        end = boundaries[(k + 1) % n]
        end_station = end["station"] if k + 1 < n else cl.length
        label = start["label"] if start["kind"] != "sf" else last_light_label
        pts = cl.arc(start["station"], start["xy"], end_station, end["xy"])
        segments.append({"label": label, "points": pts})
    return segments


def _straight_mode_zone_bounds(cl: Centreline, band: dict):
    points = band.get("points_pdf")
    if not points:
        x0, y0, x1, y1 = band["bbox"]
        points = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    projected = [cl.project(p) for p in points]
    anchor = projected[0]["station"]
    half = cl.length / 2.0

    def signed_delta(s: float) -> float:
        d = (s - anchor + half) % cl.length - half
        return d

    entry = min(projected, key=lambda p: signed_delta(p["station"]))
    exit_ = max(projected, key=lambda p: signed_delta(p["station"]))
    return entry, exit_


def _build(result: dict) -> dict:
    ge = result["graphical_elements"]
    centreline = ge.get("track_centreline")
    if not centreline:
        raise ValueError("no track_centreline in this extract; cannot build an SVG")
    cl = Centreline(centreline["points_pdf"])

    sf = ge.get("sf_line")
    sf_xy = np.array(sf["pdf_xy"], dtype=float) if sf else cl.pts[0]

    groups: dict[str, list[str]] = {
        "track-centerline": [], "marshall-sector": [], "marshall-sector-outline": [],
        "corner-marker": [], "corner-label": [], "marshall-light": [], "marshall-post": [],
        "straight-mode-normal": [], "straight-mode-low": [], "track-marker": [],
    }
    counts: dict[str, int] = {}
    warnings: list[str] = []

    def check(feature_desc: str, proj: dict):
        if proj.get("suspicious"):
            warnings.append(f"{feature_desc}: circle-fit deviated {proj['deviation_pt']:.2f} pt "
                             f"from the plain nearest-point projection -- possible bad fit")
        return proj

    groups["track-centerline"].append(
        _path_el(_closed_path_d(cl.pts.tolist()), "track-centerline"))
    counts["track-centerline"] = 1

    sectors = _build_marshal_sectors(cl, sf_xy, ge.get("marshal_lights") or [])
    for seg in sectors:
        label = seg["label"] if seg["label"] is not None else "1"
        d = _path_d(seg["points"])
        groups["marshall-sector"].append(
            _path_el(d, "marshall-sector", {"data-sector": f"SECTOR {label}"}))
        groups["marshall-sector-outline"].append(
            _path_el(d, "marshall-sector-outline", {"data-sector": f"SECTOR {label}"}))
    counts["marshall-sector"] = len(sectors)
    counts["marshall-sector-outline"] = len(sectors)

    corner_labels = sorted(
        ge.get("corner_labels") or [],
        key=lambda m: _corner_label_sort_key(m["label"]))
    for m in corner_labels:
        proj = check(f"corner {m['label']}", cl.project(m["pdf_xy"]))
        groups["corner-marker"].append(
            _rect_line_el(proj["xy"], proj["tangent"], "track-marker corner-marker",
                          {"data-corner": m["label"]}))
        groups["corner-label"].append(
            _offset_marker_el(proj["xy"], m["pdf_xy"], "corner-label", {"data-corner": m["label"]}))
        groups["corner-label"].append(
            _offset_text_el(proj["xy"], m["pdf_xy"], m["label"], "corner-label-text",
                            {"data-corner": m["label"]}))
    counts["corner-marker"] = len(corner_labels)
    counts["corner-label"] = len(corner_labels)

    for m in ge.get("marshal_lights") or []:
        proj = cl.project(m["pdf_xy"])
        groups["marshall-light"].append(
            _offset_rect_el(proj["xy"], m["pdf_xy"], "marshall-light", {"data-light": m["label"]}))
        groups["marshall-light"].append(
            _offset_text_el(proj["xy"], m["pdf_xy"], m["label"], "marshall-light-text",
                            {"data-light": m["label"]}))
    counts["marshall-light"] = len(ge.get("marshal_lights") or [])

    for m in ge.get("marshal_posts") or []:
        proj = cl.project(m["pdf_xy"])
        groups["marshall-post"].append(
            _offset_marker_el(proj["xy"], m["pdf_xy"], "marshall-post", {"data-post": m["label"]}))
        groups["marshall-post"].append(
            _offset_text_el(proj["xy"], m["pdf_xy"], "M", "marshall-post-text",
                            {"data-post": m["label"]}))
    counts["marshall-post"] = len(ge.get("marshal_posts") or [])

    for band in ge.get("straight_mode_markers") or []:
        tag = band.get("tag")
        cls = "straight-mode-normal" if tag == "normal_grip" else "straight-mode-low"
        marker_cls = "straight-mode-marker-normal" if tag == "normal_grip" else "straight-mode-marker-low"
        zone = band.get("zone") or "unlabelled"
        entry, exit_ = _straight_mode_zone_bounds(cl, band)
        check(f"straight-mode {tag} zone {zone} entry", entry)
        check(f"straight-mode {tag} zone {zone} exit", exit_)
        pts = cl.arc(entry["station"], entry["xy"], exit_["station"], exit_["xy"])
        groups[cls].append(_path_el(_path_d(pts), cls, {"data-zone": zone}))
        groups["track-marker"].append(_rect_line_el(
            entry["xy"], entry["tangent"], f"track-marker {marker_cls} straight-mode-start",
            {"data-zone": zone}))
        groups["track-marker"].append(_rect_line_el(
            exit_["xy"], exit_["tangent"], f"track-marker {marker_cls} straight-mode-end",
            {"data-zone": zone}))
    counts["straight-mode-normal"] = sum(1 for b in ge.get("straight_mode_markers") or []
                                         if b.get("tag") == "normal_grip")
    counts["straight-mode-low"] = sum(1 for b in ge.get("straight_mode_markers") or []
                                      if b.get("tag") == "low_grip")

    if sf is not None:
        sf_proj = check("SF line", cl.project(sf_xy))
        groups["track-marker"].append(_rect_line_el(sf_xy, sf_proj["tangent"], "track-marker start-finish"))
    da = ge.get("direction_arrow") or {}
    if da.get("status") != "not identified" and da.get("tip_pdf_xy"):
        proj = check("grid-start arrow", cl.project(da["tip_pdf_xy"]))
        groups["track-marker"].append(_rect_line_el(proj["xy"], proj["tangent"], "track-marker grid-start"))
    st = ge.get("speed_trap_marker")
    if st is not None:
        proj = check("speed trap", cl.project(st["pdf_xy"]))
        groups["track-marker"].append(_rect_line_el(proj["xy"], proj["tangent"], "track-marker speed-trap"))
    s1 = ge.get("s1_marker")
    if s1 is not None:
        proj = check("S1", cl.project(s1["pdf_xy"]))
        groups["track-marker"].append(
            _rect_line_el(proj["xy"], proj["tangent"], "track-marker track-sector track-sector-1"))
    s2 = ge.get("s2_marker")
    if s2 is not None:
        proj = check("S2", cl.project(s2["pdf_xy"]))
        groups["track-marker"].append(
            _rect_line_el(proj["xy"], proj["tangent"], "track-marker track-sector track-sector-2"))
    for ot in ge.get("overtake_markers") or []:
        kind = ot.get("label_kind")
        sub = "overtake-mode-detection" if kind == "D" else (
            "overtake-mode-activation" if kind == "A" else "overtake-mode")
        proj = check(f"overtake marker ({kind})", cl.project(ot["pdf_xy"]))
        groups["track-marker"].append(
            _rect_line_el(proj["xy"], proj["tangent"], f"track-marker overtake-mode {sub}"))

    counts["track-marker"] = len(groups["track-marker"])

    rotation_deg = _choose_rotation_deg(cl, sf_xy)

    return {"groups": groups, "counts": counts, "warnings": warnings,
            "mediabox": result["source"]["mediabox"],
            "content_bbox": _content_bbox(_rotate_points(cl.pts, rotation_deg)),
            "rotation_deg": rotation_deg, "notice": result.get("_notice")}


def _content_bbox(pts: np.ndarray) -> tuple[float, float, float, float]:
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    margin = max(40.0, 0.05 * max(x1 - x0, y1 - y0))
    return (x0 - margin, y0 - margin, x1 + margin, y1 + margin)


SHARED_CSS_URL = "/static/css/tracks.css"


def _svg_document(built: dict, notice_text: str, css_href: str | None) -> str:
    mb = built["content_bbox"]
    rotation_deg = built["rotation_deg"]
    width, height = mb[2] - mb[0], mb[3] - mb[1]
    lines = [
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>",
    ]
    if css_href:
        lines.append(f'<?xml-stylesheet type="text/css" href="{escape(css_href)}"?>')
    lines += [
        f"<!-- {escape(notice_text)} -->",
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{_fmt(mb[0])} {_fmt(mb[1])} '
        f'{_fmt(width)} {_fmt(height)}" width="{_fmt(width)}" height="{_fmt(height)}">',
        f'<g class="track" transform="translate(0, {_fmt(mb[1] + mb[3])}) scale(1, -1) '
        f'rotate({_fmt(rotation_deg)})">',
    ]
    for group_name in ("track-centerline", "marshall-sector-outline", "marshall-sector",
                       "straight-mode-normal", "straight-mode-low",
                       "corner-marker", "corner-label", "marshall-light", "marshall-post",
                       "track-marker"):
        for el in built["groups"].get(group_name, []):
            lines.append(el)
    lines.append("</g>")
    lines.append("</svg>")
    return "\n".join(lines)


def _notice_text(notice: dict | None) -> str:
    if not notice:
        return "Generated by F1Unleashed. See the source JSON's own _notice block for full terms."
    return (f"{notice.get('source', '')} {notice.get('usage', '')} {notice.get('scope', '')} "
            f"{notice.get('generator', '')} Generated at {notice.get('generated_at', '')}.")


def generate_svg(json_path: str | Path, output_path: str | Path | None = None) -> dict:
    result = json.loads(Path(json_path).read_text())
    built = _build(result)

    if output_path is None:
        stem = Path(json_path).stem
        out_dir = DATA_DIR / "fia_track_svgs"
        out_dir.mkdir(parents=True, exist_ok=True)
        output_path = out_dir / f"{stem}.svg"
    else:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

    svg_text = _svg_document(built, _notice_text(built["notice"]), SHARED_CSS_URL)
    output_path.write_text(svg_text)
    return {"path": str(output_path), "css_path": SHARED_CSS_URL,
            "counts": built["counts"], "warnings": built["warnings"]}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", required=True)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    info = generate_svg(args.json, args.out)
    print(json.dumps(info, indent=2))
