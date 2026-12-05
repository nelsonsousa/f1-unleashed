"""Normal projection."""

from __future__ import annotations

import logging
import math
import os
from time import thread_time_ns
from typing import NamedTuple

import numpy as np

from app.processing import projection_stats, speed_integration

logger = logging.getLogger(__name__)

_NEWTON_MAX = 40
_NEWTON_TOL = 1e-13
_GATE_SPEED = 100.0
_GATE_CAP = 200.0
_GATE_BACK = 0.1
_CACHE_MAX = 250_000
LOCATE_RADII_M = (50.0, 100.0)
LOCATE_BACK_M = 50.0
LOCATE_FAST_MS = 400.0 / 3.6
LOCATE_SLOW_MS = 100.0 / 3.6
LOCATE_OUTAGE_S = 3.0
LOCATE_STALE_S = 60.0
PROJECTION_ENV = "APP_PROJECTION"
_MODES = ("auto", "numpy", "c")
_announced: set = set()


def _announce(key, level, message, *args) -> None:
    if key not in _announced:
        _announced.add(key)
        logger.log(level, message, *args)


def projection_backend():
    raw = os.environ.get(PROJECTION_ENV, "auto").strip().lower() or "auto"
    mode = raw if raw in _MODES else "auto"
    if mode != raw:
        _announce(("bad", raw), logging.WARNING, "%s=%r is not one of %s, using auto", PROJECTION_ENV, raw, _MODES)
    if mode == "numpy":
        _announce(("numpy", mode), logging.INFO, "projection backend: numpy (forced by %s)", PROJECTION_ENV)
        return None
    from app.processing import projection_kernel
    try:
        backend = projection_kernel.load()
    except projection_kernel.KernelUnavailable as exc:
        if mode == "c":
            raise RuntimeError(f"{PROJECTION_ENV}=c but the compiled projection library is unavailable: {exc}") from exc
        _announce(("numpy", mode), logging.WARNING, "projection backend: numpy (compiled library unavailable: %s)", exc)
        return None
    _announce(("c", mode), logging.INFO, "projection backend: c (%s)", backend.path)
    return backend


class Projection(NamedTuple):
    station: float
    point: np.ndarray
    tangent: np.ndarray
    offset: float
    distance: float
    index: int
    u: float
    n_roots: int
    converged: bool


class NormalProjector:
    def __init__(self, points):
        pts = np.asarray(points, dtype=float)
        if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 3:
            raise ValueError("a closed centreline needs at least three 2D points")
        if float(np.hypot(*(pts[-1] - pts[0]))) < 1e-9:
            raise ValueError("the closing point must not repeat the first point")
        self.pts = pts
        self.n = len(pts)
        nxt = np.roll(pts, -1, axis=0)
        seg = nxt - pts
        self.seg_len = np.hypot(seg[:, 0], seg[:, 1])
        if float(self.seg_len.min()) <= 0.0:
            raise ValueError("duplicate consecutive points")
        self.length = float(self.seg_len.sum())
        self.station = np.concatenate([[0.0], np.cumsum(self.seg_len)])[:-1]
        chord = seg / self.seg_len[:, None]
        bis = chord + np.roll(chord, 1, axis=0)
        norm = np.hypot(bis[:, 0], bis[:, 1])
        norm[norm < 1e-12] = 1.0
        self.vertex_tangent = bis / norm[:, None]
        self._chord = chord
        self._cache: dict[float, dict[float, tuple | None]] = {}
        self._cache_size = 0
        backend = projection_backend()
        self._fast = None
        if backend is not None:
            from app.processing.projection_kernel import FastProjector, Geometry
            self._fast = FastProjector(backend, Geometry.from_projector(self))
        self._stats = projection_stats.get()
        self._counter = None if self._stats is None else self._stats.counter("numpy" if backend is None else "c")

    def _hermite(self, i, u):
        i = np.asarray(i)
        u = np.asarray(u, dtype=float)
        j = (i + 1) % self.n
        h = self.seg_len[i]
        p0, p1 = self.pts[i], self.pts[j]
        m0 = self.vertex_tangent[i] * h[..., None]
        m1 = self.vertex_tangent[j] * h[..., None]
        u2, u3 = u * u, u * u * u
        h00 = (2 * u3 - 3 * u2 + 1)[..., None]
        h10 = (u3 - 2 * u2 + u)[..., None]
        h01 = (-2 * u3 + 3 * u2)[..., None]
        h11 = (u3 - u2)[..., None]
        d00 = (6 * u2 - 6 * u)[..., None]
        d10 = (3 * u2 - 4 * u + 1)[..., None]
        d01 = (-6 * u2 + 6 * u)[..., None]
        d11 = (3 * u2 - 2 * u)[..., None]
        c = h00 * p0 + h10 * m0 + h01 * p1 + h11 * m1
        dc = d00 * p0 + d10 * m0 + d01 * p1 + d11 * m1
        return c, dc

    def point_at_segment(self, i: int, u: float) -> np.ndarray:
        return self._hermite(np.array(i), np.array(u))[0]

    def tangent_at_segment(self, i: int, u: float) -> np.ndarray:
        dc = self._hermite(np.array(i), np.array(u))[1]
        return dc / float(np.hypot(dc[0], dc[1]))

    def locate(self, station: float) -> tuple[int, float]:
        s = station % self.length
        i = int(np.searchsorted(self.station, s, side="right")) - 1
        i = max(0, min(i, self.n - 1))
        return i, (s - self.station[i]) / self.seg_len[i]

    def radius(self) -> np.ndarray:
        prev = np.roll(self._chord, 1, axis=0)
        cross = prev[:, 0] * self._chord[:, 1] - prev[:, 1] * self._chord[:, 0]
        dot = (prev * self._chord).sum(1)
        ang = np.abs(np.arctan2(cross, dot))
        arc = 0.5 * (self.seg_len + np.roll(self.seg_len, 1))
        with np.errstate(divide="ignore"):
            return np.where(ang > 1e-12, arc / np.maximum(ang, 1e-12), np.inf)

    def _solve(self, f: np.ndarray, i: int) -> float:
        j = (i + 1) % self.n
        h = float(self.seg_len[i])
        fx, fy = float(f[0]), float(f[1])
        p0x, p0y = float(self.pts[i, 0]), float(self.pts[i, 1])
        p1x, p1y = float(self.pts[j, 0]), float(self.pts[j, 1])
        m0x, m0y = h * float(self.vertex_tangent[i, 0]), h * float(self.vertex_tangent[i, 1])
        m1x, m1y = h * float(self.vertex_tangent[j, 0]), h * float(self.vertex_tangent[j, 1])
        sx, sy = p1x - p0x, p1y - p0y
        u = ((fx - p0x) * sx + (fy - p0y) * sy) / (sx * sx + sy * sy)
        u = 0.0 if u < 0.0 else (1.0 if u > 1.0 else u)
        lo, hi = 0.0, 1.0
        for _ in range(_NEWTON_MAX):
            u2 = u * u
            u3 = u2 * u
            h00, h10, h01, h11 = 2 * u3 - 3 * u2 + 1, u3 - 2 * u2 + u, -2 * u3 + 3 * u2, u3 - u2
            d00, d10, d01, d11 = 6 * u2 - 6 * u, 3 * u2 - 4 * u + 1, -6 * u2 + 6 * u, 3 * u2 - 2 * u
            e00, e10, e01, e11 = 12 * u - 6, 6 * u - 4, -12 * u + 6, 6 * u - 2
            cx = h00 * p0x + h10 * m0x + h01 * p1x + h11 * m1x
            cy = h00 * p0y + h10 * m0y + h01 * p1y + h11 * m1y
            dx = d00 * p0x + d10 * m0x + d01 * p1x + d11 * m1x
            dy = d00 * p0y + d10 * m0y + d01 * p1y + d11 * m1y
            ex = e00 * p0x + e10 * m0x + e01 * p1x + e11 * m1x
            ey = e00 * p0y + e10 * m0y + e01 * p1y + e11 * m1y
            rx, ry = fx - cx, fy - cy
            g = rx * dx + ry * dy
            if g >= 0.0:
                lo = u
            else:
                hi = u
            gp = -(dx * dx + dy * dy) + rx * ex + ry * ey
            un = u - g / gp if gp != 0.0 else 0.5 * (lo + hi)
            if not (lo < un < hi):
                un = 0.5 * (lo + hi)
            if abs(un - u) < _NEWTON_TOL:
                return un
            u = un
        return u

    def _refine(self, f: np.ndarray, idx: np.ndarray) -> np.ndarray:
        return np.array([self._solve(f, int(i)) for i in idx])

    def _candidates(self, f: np.ndarray):
        g = ((f - self.pts) * self.vertex_tangent).sum(1)
        return np.nonzero((g >= 0.0) & (np.roll(g, -1) < 0.0))[0]

    def _evaluate(self, f: np.ndarray, idx: np.ndarray):
        u = self._refine(f, idx)
        c, dc = self._hermite(idx, u)
        dv = f - c
        dist = np.hypot(dv[:, 0], dv[:, 1])
        st = (self.station[idx] + u * self.seg_len[idx]) % self.length
        return u, c, dc, dv, dist, st

    def _lookup(self, f: np.ndarray):
        x, y = float(f[0]), float(f[1])
        row = self._cache.get(x)
        if row is not None:
            hit = row.get(y, False)
            if hit is not False:
                if self._stats is not None:
                    self._stats.cache_hits += 1
                return hit
        if self._stats is not None:
            self._stats.cache_misses += 1
        idx = self._candidates(f)
        if len(idx) == 0:
            val = None
        else:
            val = (idx,) + self._evaluate(f, idx)
            for a in val:
                a.setflags(write=False)
        if self._cache_size < _CACHE_MAX:
            if row is None:
                row = self._cache[x] = {}
            row[y] = val
            self._cache_size += 1
        return val

    def _pick(self, idx, u, c, dc, dv, dist, st, n_roots, mask=None):
        k = int(dist.argmin()) if mask is None else int(np.where(mask, dist, np.inf).argmin())
        t = dc[k] / float(np.hypot(dc[k, 0], dc[k, 1]))
        return Projection(float(st[k]), c[k], t, float(t[0] * dv[k, 1] - t[1] * dv[k, 0]),
                          float(dist[k]), int(idx[k]), float(u[k]), n_roots, True)

    @staticmethod
    def _gate_active(prev_station, dt) -> bool:
        if prev_station is None or dt is None:
            return False
        if not (math.isfinite(prev_station) and math.isfinite(dt)):
            return False
        return dt > 0.0

    def _eligible(self, st, prev_station, dt):
        limit = min(_GATE_SPEED * dt, _GATE_CAP)
        half = self.length / 2.0
        d = ((st - prev_station + half) % self.length) - half
        mask = (d >= -_GATE_BACK * limit) & (d <= limit)
        return mask if mask.any() else None

    def project(self, xy, prev_station: float | None = None, dt: float | None = None) -> Projection:
        counter = self._counter
        if counter is None or not counter.count():
            return self._project(xy, prev_station, dt)
        t0 = thread_time_ns()
        try:
            return self._project(xy, prev_station, dt)
        finally:
            counter.add(thread_time_ns() - t0)

    def project_with_samples(self, xy, prev_station, t_prev, t, samples):
        counter = self._counter
        if counter is None or not counter.count():
            return self._project_with_samples(xy, prev_station, t_prev, t, samples)
        t0 = thread_time_ns()
        try:
            return self._project_with_samples(xy, prev_station, t_prev, t, samples)
        finally:
            counter.add(thread_time_ns() - t0)

    def _project(self, xy, prev_station: float | None = None, dt: float | None = None) -> Projection:
        if self._fast is not None:
            return self._fast.project(Projection, xy, prev_station, dt)
        f = np.asarray(xy, dtype=float)
        hit = self._lookup(f)
        if hit is None:
            d = np.hypot(*(self.pts - f).T)
            i = int(d.argmin())
            seg = self.pts[(i + 1) % self.n] - self.pts[i]
            u = float(np.clip(((f - self.pts[i]) @ seg) / float(seg @ seg), 0.0, 1.0))
            c = self.point_at_segment(i, u)
            t = self.tangent_at_segment(i, u)
            dv = f - c
            dist = float(np.hypot(*dv))
            return Projection(float(self.station[i] + u * self.seg_len[i]) % self.length, c, t,
                              float(t[0] * dv[1] - t[1] * dv[0]), dist, i, u, 0, False)
        idx, u, c, dc, dv, dist, st = hit
        mask = None
        if prev_station is not None and dt is not None and self._gate_active(prev_station, dt):
            mask = self._eligible(st, float(prev_station), float(dt))
        return self._pick(idx, u, c, dc, dv, dist, st, int(len(idx)), mask)

    def project_local(self, xy, prev_station: float | None = None, dt: float | None = None) -> Projection:
        if self._fast is not None:
            return self._fast.locate(Projection, xy, prev_station, dt)
        return self._project_local_numpy(xy, prev_station, dt)

    def _project_local_numpy(self, xy, prev_station, dt) -> Projection:
        f = np.asarray(xy, dtype=float)
        idx = self._candidates(f)
        keep = None
        if len(idx):
            u, c, dc, dv, dist, st = self._evaluate(f, idx)
            for radius in LOCATE_RADII_M:
                keep = np.nonzero(dist <= radius)[0]
                if len(keep):
                    break
        if keep is None or not len(keep):
            nan = float("nan")
            return Projection(nan, np.full(2, nan), np.full(2, nan), nan, nan, -1, nan, 0, False)
        idx, u, c, dc, dv, dist, st = idx[keep], u[keep], c[keep], dc[keep], dv[keep], dist[keep], st[keep]
        k = self._local_choose(st, dist, prev_station, dt)
        return self._pick(idx, u, c, dc, dv, dist, st, int(len(idx)), np.arange(len(idx)) == k)

    def _local_choose(self, st, dist, prev_station, dt) -> int:
        if len(st) == 1:
            return 0
        usable = (prev_station is not None and dt is not None and math.isfinite(prev_station)
                  and math.isfinite(dt) and 0.0 < dt <= LOCATE_STALE_S)
        if not usable:
            return int(dist.argmin())
        rank = (st - prev_station + LOCATE_BACK_M) % self.length
        fwd = rank - LOCATE_BACK_M
        alive = np.ones(len(st), dtype=bool)
        ok = ~(fwd / dt > LOCATE_FAST_MS)
        if ok.any():
            alive = ok
        if dt > LOCATE_OUTAGE_S:
            ok = alive & ~(fwd / dt < LOCATE_SLOW_MS)
            if ok.any():
                alive = ok
        return int(np.where(alive, rank, np.inf).argmin())

    def _project_with_samples(self, xy, prev_station, t_prev, t, samples):
        if self._fast is not None:
            return self._fast.project_with_samples(Projection, speed_integration.Selection, xy, prev_station,
                                                   t_prev, t, samples)
        f = np.asarray(xy, dtype=float)
        hit = self._lookup(f)
        if hit is None:
            sel = speed_integration.select(np.empty(0), np.empty(0), prev_station, t_prev, t, samples, self.length)
            return self._project(f), sel
        idx, u, c, dc, dv, dist, st = hit
        sel = speed_integration.select(st, dist, prev_station, t_prev, t, samples, self.length)
        mask = np.zeros(len(idx), dtype=bool)
        mask[sel.index] = True
        return self._pick(idx, u, c, dc, dv, dist, st, int(len(idx)), mask), sel

    @staticmethod
    def _per_row(value, k, name):
        if value is None:
            return [None] * k
        arr = np.asarray(value, dtype=float)
        if arr.ndim == 0:
            return [float(arr)] * k
        if arr.ndim != 1 or len(arr) != k:
            raise ValueError(f"{name} must be a scalar or have length {k}")
        return [float(v) for v in arr]

    def project_batch(self, xys, prev_station=None, dt=None) -> dict:
        xys = np.asarray(xys, dtype=float).reshape(-1, 2)
        k = len(xys)
        prevs = self._per_row(prev_station, k, "prev_station")
        dts = self._per_row(dt, k, "dt")
        out = {"station": np.zeros(k), "offset": np.zeros(k), "distance": np.zeros(k),
               "n_roots": np.zeros(k, dtype=int), "converged": np.zeros(k, dtype=bool),
               "index": np.zeros(k, dtype=int)}
        for r in range(k):
            res = self.project(xys[r], prevs[r], dts[r])
            out["station"][r] = res.station
            out["offset"][r] = res.offset
            out["distance"][r] = res.distance
            out["n_roots"][r] = res.n_roots
            out["converged"][r] = res.converged
            out["index"][r] = res.index
        return out
