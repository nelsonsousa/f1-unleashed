"""Track calibration."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Optional

import numpy as np
from scipy.spatial import cKDTree

from app.trackmap_core.hull import convex_hull

ON_TRACK_STATUS = {"TRACK", "CHECKERED"}

_SCALE_BOUNDS = (0.95, 1.05)
_ICP_ITERS = 40
_ICP_TRIM = 0.85
_DENSIFY_SPACING_M = 0.5
_WHOLE_DEGREE_TOLERANCE_DEG = 0.2
_OUTLIER_TRIM_M = 10.0


class SpatialThinner:
    """Spatial thinner."""

    def __init__(self, min_spacing_m: float = 10.0):
        self._min_spacing = min_spacing_m
        self._buckets: dict[tuple[int, int], list[tuple[float, float]]] = {}
        self.points: list[tuple[float, float]] = []

    def _bucket(self, x: float, y: float) -> tuple[int, int]:
        return (int(math.floor(x / self._min_spacing)), int(math.floor(y / self._min_spacing)))

    def add(self, x: float, y: float) -> bool:
        if x == 0.0 and y == 0.0:
            return False
        bx, by = self._bucket(x, y)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for px, py in self._buckets.get((bx + dx, by + dy), ()):
                    if math.hypot(px - x, py - y) <= self._min_spacing:
                        return False
        self._buckets.setdefault((bx, by), []).append((x, y))
        self.points.append((x, y))
        return True


def _densify_loop(pts_m: np.ndarray, spacing_m: float) -> np.ndarray:
    closed = np.vstack([pts_m, pts_m[:1]])
    seg = np.diff(closed, axis=0)
    seglen = np.hypot(seg[:, 0], seg[:, 1])
    cum = np.concatenate([[0.0], np.cumsum(seglen)])
    total = cum[-1]
    if total <= 0:
        return pts_m
    s = np.arange(0.0, total, spacing_m)
    xs = np.interp(s, cum, closed[:, 0])
    ys = np.interp(s, cum, closed[:, 1])
    return np.column_stack([xs, ys])


def _min_area_bbox(pts: np.ndarray) -> dict:
    hull = convex_hull(pts)
    n = len(hull)
    if n < 2:
        centre = pts.mean(axis=0) if len(pts) else np.zeros(2)
        return {"centre": centre, "angle": 0.0, "w": 0.0, "h": 0.0}
    best = None
    for i in range(n):
        p1, p2 = hull[i], hull[(i + 1) % n]
        edge = p2 - p1
        if np.hypot(*edge) < 1e-9:
            continue
        angle = math.atan2(edge[1], edge[0])
        c, s = math.cos(-angle), math.sin(-angle)
        R = np.array([[c, -s], [s, c]])
        rotated = hull @ R.T
        lo, hi = rotated.min(axis=0), rotated.max(axis=0)
        w, h = hi - lo
        area = float(w * h)
        if best is None or area < best[0]:
            centre = ((lo + hi) / 2.0) @ R
            best = (area, angle, float(w), float(h), centre)
    _, angle, w, h, centre = best
    if h > w:
        w, h, angle = h, w, angle + math.pi / 2
    return {"centre": centre, "angle": angle, "w": w, "h": h}


def _bbox_candidates(box_live: dict, box_ref: dict) -> list[dict]:
    if box_live["w"] < 1e-6 or box_live["h"] < 1e-6:
        return []
    scale = 0.5 * (box_ref["w"] / box_live["w"] + box_ref["h"] / box_live["h"])
    cands = []
    for extra in (0.0, math.pi / 2, math.pi, 3 * math.pi / 2):
        theta = box_ref["angle"] - box_live["angle"] + extra
        c, s = math.cos(theta), math.sin(theta)
        R = np.array([[c, -s], [s, c]])
        t = box_ref["centre"] - scale * (R @ box_live["centre"])
        cands.append({"theta": theta, "scale": scale, "t": t})
    return cands


def _apply(pts: np.ndarray, theta: float, scale: float, t: np.ndarray) -> np.ndarray:
    c, s = math.cos(theta), math.sin(theta)
    R = np.array([[c, -s], [s, c]])
    return scale * (pts @ R.T) + t


def _score(pts: np.ndarray, theta: float, scale: float, t: np.ndarray, tree: cKDTree) -> float:
    d, _ = tree.query(_apply(pts, theta, scale, t))
    return float(np.median(d))


def _distances(pts: np.ndarray, theta: float, scale: float, t: np.ndarray, tree: cKDTree) -> np.ndarray:
    d, _ = tree.query(_apply(pts, theta, scale, t))
    return d


def _umeyama(P: np.ndarray, Q: np.ndarray) -> tuple[float, float, np.ndarray]:
    mp, mq = P.mean(0), Q.mean(0)
    Pc, Qc = P - mp, Q - mq
    H = Pc.T @ Qc
    U, S, Vt = np.linalg.svd(H)
    d = np.sign(np.linalg.det(Vt.T @ U.T))
    D = np.diag([1.0, d])
    R = Vt.T @ D @ U.T
    var_p = (Pc ** 2).sum()
    scale = float((S * np.array([1.0, d])).sum() / var_p) if var_p > 0 else 1.0
    theta = math.atan2(R[1, 0], R[0, 0])
    t = mq - scale * (R @ mp)
    return scale, theta, t


def _refine(pts: np.ndarray, tree: cKDTree, theta0: float, scale0: float,
            t0: np.ndarray, scale_bounds=_SCALE_BOUNDS) -> tuple[float, float, np.ndarray]:
    lo_s, hi_s = scale_bounds
    theta, scale, t = theta0, min(hi_s, max(lo_s, scale0)), np.asarray(t0, dtype=float)
    for _ in range(_ICP_ITERS):
        q = _apply(pts, theta, scale, t)
        dist, idx = tree.query(q)
        k = max(8, int(_ICP_TRIM * len(q)))
        sel = np.argsort(dist)[:k]
        src, tgt = pts[sel], tree.data[idx[sel]]
        new_scale, new_theta, _ = _umeyama(src, tgt)
        new_scale = min(hi_s, max(lo_s, new_scale))
        c2, s2 = math.cos(new_theta), math.sin(new_theta)
        R2 = np.array([[c2, -s2], [s2, c2]])
        new_t = tgt.mean(0) - new_scale * (R2 @ src.mean(0))
        converged = (abs(new_theta - theta) < 1e-7 and abs(new_scale - scale) < 1e-9
                     and np.allclose(new_t, t, atol=1e-6))
        theta, scale, t = new_theta, new_scale, new_t
        if converged:
            break
    return theta, scale, t


DEFAULT_BAND_M = 12.0


def load_band_m(event_dir: Path) -> float:
    try:
        value = json.loads((Path(event_dir) / "trackMetadata.json").read_text()).get("band_m")
    except (OSError, ValueError, AttributeError):
        return DEFAULT_BAND_M
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < float("inf"):
        return float(value)
    return DEFAULT_BAND_M


def load_centreline_points_m(event_dir: Path) -> Optional[np.ndarray]:
    meta_path = Path(event_dir) / "trackMetadata.json"
    try:
        meta = json.loads(meta_path.read_text())
    except (OSError, ValueError):
        return None

    svg_to_meters = meta.get("svg_to_meters")
    centreline = meta.get("centreline_points_pdf")
    if not centreline or not svg_to_meters:
        return None
    return np.asarray(centreline, dtype=float) * float(svg_to_meters)


def fit_transform(centreline_pts_m: np.ndarray, live_pts_m: np.ndarray,
                   prior: Optional[dict] = None) -> Optional[dict]:
    live = np.asarray(live_pts_m, dtype=float)
    centreline = np.asarray(centreline_pts_m, dtype=float)
    if len(live) < 3 or len(centreline) < 3:
        return None

    dense = _densify_loop(centreline, _DENSIFY_SPACING_M)
    tree = cKDTree(dense)

    if prior is not None:
        theta0 = math.radians(prior["rotation_deg"])
        scale0 = prior["scale"]
        t0 = np.array([prior["tx"], prior["ty"]], dtype=float)
    else:
        box_live = _min_area_bbox(live)
        box_ref = _min_area_bbox(centreline)
        cands = _bbox_candidates(box_live, box_ref)
        if not cands:
            return None
        scored = [(_score(live, c["theta"], c["scale"], c["t"], tree), c) for c in cands]
        scored.sort(key=lambda kv: kv[0])
        best = scored[0][1]
        theta0, scale0, t0 = best["theta"], best["scale"], best["t"]

    theta, scale, t = _refine(live, tree, theta0, scale0, t0)

    dist1 = _distances(live, theta, scale, t, tree)
    clean_mask = dist1 <= _OUTLIER_TRIM_M
    if clean_mask.sum() >= 3 and not clean_mask.all():
        theta, scale, t = _refine(live[clean_mask], tree, theta, scale, t)

    theta_deg = math.degrees(theta)
    rounded_deg = round(theta_deg)
    if abs(theta_deg - rounded_deg) <= _WHOLE_DEGREE_TOLERANCE_DEG:
        theta = math.radians(rounded_deg)

    residual = _score(live[clean_mask] if clean_mask.sum() >= 3 else live, theta, scale, t, tree)

    return {
        "rotation_deg": math.degrees(theta) % 360.0,
        "tx": float(t[0]),
        "ty": float(t[1]),
        "scale": float(scale),
        "residual_m": residual,
    }
