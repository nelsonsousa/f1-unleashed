"""Smooth centerline."""
from __future__ import annotations

import numpy as np
from scipy.signal import savgol_filter

from app.trackmap_core.resample import DS_GRID_M

TAU = 6.0
PAD_M = 100.0
CR_ALPHA = 0.5
CR_SUBDIVISIONS = 200
SG_DEGREE = 3
SG_WINDOW_TAU_MULT = 2.5


def seg_closed(pts):
    p = np.vstack([pts, pts[:1]])
    return np.linalg.norm(np.diff(p, axis=0), axis=1)


def seg_open(pts):
    return np.linalg.norm(np.diff(pts, axis=0), axis=1)


def loop_len(P):
    return float(seg_closed(P).sum())


def straight_pad(pts, pad_m=PAD_M, n_local=5):
    d = pts[0] - pts[-1]
    d = d / np.linalg.norm(d)
    ds = seg_open(pts)
    dpre = float(np.median(ds[:n_local]))
    dpost = float(np.median(ds[-n_local:]))
    kpre = int(np.ceil(pad_m / dpre))
    kpost = int(np.ceil(pad_m / dpost))
    pre = np.array([pts[0] - k * dpre * d for k in range(kpre, 0, -1)])
    post = np.array([pts[-1] + k * dpost * d for k in range(1, kpost + 1)])
    return np.vstack([pre, pts, post]), kpre, kpost


def fb_exponential(pts, tau):
    ds = seg_open(pts)
    n = len(pts)
    f = np.empty_like(pts)
    y = pts[0].copy()
    f[0] = y
    for i in range(1, n):
        a = -np.expm1(-ds[i - 1] / tau)
        y = y + a * (pts[i] - y)
        f[i] = y
    b = np.empty_like(pts)
    y = f[-1].copy()
    b[-1] = y
    for i in range(n - 2, -1, -1):
        a = -np.expm1(-ds[i] / tau)
        y = y + a * (f[i] - y)
        b[i] = y
    return b


def smooth_side(pts, tau):
    padded, kpre, kpost = straight_pad(pts)
    sm = fb_exponential(padded, tau)
    return sm[kpre:len(sm) - kpost]


def catmull_rom_closed(pts, alpha=CR_ALPHA, sub=CR_SUBDIVISIONS):
    n = len(pts)
    P = np.vstack([pts[-1], pts, pts[0], pts[1]])
    u = np.linspace(0.0, 1.0, sub, endpoint=False)
    out = []
    for k in range(n):
        p0, p1, p2, p3 = P[k], P[k + 1], P[k + 2], P[k + 3]
        t0 = 0.0
        t1 = t0 + max(np.linalg.norm(p1 - p0), 1e-12) ** alpha
        t2 = t1 + max(np.linalg.norm(p2 - p1), 1e-12) ** alpha
        t3 = t2 + max(np.linalg.norm(p3 - p2), 1e-12) ** alpha
        t = t1 + u * (t2 - t1)
        tt = t[:, None]
        A1 = (t1 - tt) / (t1 - t0) * p0 + (tt - t0) / (t1 - t0) * p1
        A2 = (t2 - tt) / (t2 - t1) * p1 + (tt - t1) / (t2 - t1) * p2
        A3 = (t3 - tt) / (t3 - t2) * p2 + (tt - t2) / (t3 - t2) * p3
        B1 = (t2 - tt) / (t2 - t0) * A1 + (tt - t0) / (t2 - t0) * A2
        B2 = (t3 - tt) / (t3 - t1) * A2 + (tt - t1) / (t3 - t1) * A3
        out.append((t2 - tt) / (t2 - t1) * B1 + (tt - t1) / (t2 - t1) * B2)
    return np.vstack(out)


def resample_uniform(dense, ds_target=DS_GRID_M):
    d = np.vstack([dense, dense[:1]])
    seg = np.linalg.norm(np.diff(d, axis=0), axis=1)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    L = s[-1]
    n = int(round(L / ds_target))
    ds_actual = L / n
    sq = np.arange(n) * ds_actual
    return np.column_stack([np.interp(sq, s, d[:, 0]), np.interp(sq, s, d[:, 1])]), L


def curvature(grid, ds_grid, tau=TAU):
    w = int(round(SG_WINDOW_TAU_MULT * tau / ds_grid))
    if w % 2 == 0:
        w += 1
    w = max(w, SG_DEGREE + 2 + (SG_DEGREE % 2 == 0))
    if w % 2 == 0:
        w += 1
    kw = dict(window_length=w, polyorder=SG_DEGREE, delta=ds_grid, mode="wrap")
    x, y = grid[:, 0], grid[:, 1]
    x1, x2 = savgol_filter(x, deriv=1, **kw), savgol_filter(x, deriv=2, **kw)
    y1, y2 = savgol_filter(y, deriv=1, **kw), savgol_filter(y, deriv=2, **kw)
    return (x1 * y2 - y1 * x2) / np.power(x1 ** 2 + y1 ** 2, 1.5)


def smooth_loop(points_m, tau=TAU):
    sm = smooth_side(points_m, tau)
    dense = catmull_rom_closed(sm)
    grid, length = resample_uniform(dense)
    return {"smoothed": sm, "dense": dense, "grid": grid, "length": length}


def refine_scale(dense, published_length_m):
    factor = published_length_m / loop_len(dense)
    grid, _ = resample_uniform(dense * factor)
    closing = published_length_m / loop_len(grid)
    return grid * closing, factor * closing


def smooth_and_refine(points_m, published_length_m, tau=TAU):
    r = smooth_loop(points_m, tau)
    grid, factor = refine_scale(r["dense"], published_length_m)
    return {"grid": grid, "scale_factor": factor, "length_before_refine": r["length"],
            "length_after_refine": loop_len(grid), "smoothed": r["smoothed"],
            "raw_grid": r["grid"]}
