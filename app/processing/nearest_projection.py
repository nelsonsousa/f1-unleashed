"""Nearest projection."""

from __future__ import annotations

import math
from typing import NamedTuple, Optional

import numpy as np

RADII_M = (50.0, 100.0)
BACK_M = 50.0
FAST_MS = 400.0 / 3.6
SLOW_MS = 100.0 / 3.6
OUTAGE_S = 3.0
STALE_S = 60.0


class Fix(NamedTuple):
    station: float
    offset: float
    distance: float
    n_candidates: int


class NearestProjector:
    def __init__(self, points):
        pts = np.asarray(points, dtype=float)
        if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 3:
            raise ValueError("a closed centreline needs at least three 2D points")
        seg_len = np.hypot(*(np.roll(pts, -1, axis=0) - pts).T)
        if float(seg_len.min()) <= 0.0:
            raise ValueError("duplicate consecutive points")
        span = np.roll(pts, -1, axis=0) - np.roll(pts, 1, axis=0)
        self.pts = pts
        self.length = float(seg_len.sum())
        self._station = np.concatenate([[0.0], np.cumsum(seg_len)])[:-1]
        self._tangent = span / np.hypot(span[:, 0], span[:, 1])[:, None]

    def locate(self, xy, prev_station: Optional[float] = None, dt: Optional[float] = None) -> Optional[Fix]:
        f = np.asarray(xy, dtype=float)
        dv = f - self.pts
        dist = np.hypot(dv[:, 0], dv[:, 1])
        for radius in RADII_M:
            keep = self._closest_per_run(dist <= radius, dist)
            if len(keep):
                break
        else:
            return None
        k = self._choose(self._station[keep], dist[keep], prev_station, dt)
        i = int(keep[k])
        t = self._tangent[i]
        offset = float(t[0] * dv[i, 1] - t[1] * dv[i, 0])
        return Fix(float(self._station[i]), offset, float(dist[i]), int(len(keep)))

    @staticmethod
    def _closest_per_run(inside, dist) -> np.ndarray:
        idx = np.nonzero(inside)[0]
        if len(idx) == 0:
            return idx
        n = len(inside)
        runs = np.split(idx, np.nonzero(np.diff(idx) > 1)[0] + 1)
        if len(runs) > 1 and runs[0][0] == 0 and runs[-1][-1] == n - 1:
            runs[0] = np.concatenate([runs[-1], runs[0]])
            runs.pop()
        return np.array([run[int(dist[run].argmin())] for run in runs], dtype=int)

    def _choose(self, st, dist, prev_station, dt) -> int:
        if len(st) == 1:
            return 0
        usable = (prev_station is not None and dt is not None and math.isfinite(prev_station)
                  and math.isfinite(dt) and 0.0 < dt <= STALE_S)
        if not usable:
            return int(dist.argmin())
        rank = (st - prev_station + BACK_M) % self.length
        fwd = rank - BACK_M
        alive = np.ones(len(st), dtype=bool)
        ok = ~(fwd / dt > FAST_MS)
        if ok.any():
            alive = ok
        if dt > OUTAGE_S:
            ok = alive & ~(fwd / dt < SLOW_MS)
            if ok.any():
                alive = ok
        return int(np.where(alive, rank, np.inf).argmin())
