from __future__ import annotations

import math
from typing import NamedTuple, Optional, Sequence

import numpy as np

W_MIN_M = 30.0
W_MAX = 0.5
W_MIN_REL = 0.10
BACK_M = 10.0
MAX_GAP_S = 1.0
TEL_JOIN_S = 1.0
END_JOIN_S = 2.0
HELD_RUN_S = 1.0
MAX_INTERVAL_S = 20.0
MAX_SPEED_KMH = 432.0
MAX_PERCENT = 100.0
WINDOW_BACK_M = 50.0
WINDOW_FWD_M = 200.0
WINDOW_FRESH_S = 1.0

NEAREST = "NEAREST"
NEAREST_IN_REGION = "NEAREST_IN_REGION"
INTEGRATED = "INTEGRATED"
WINDOW_A = "WINDOW_A"
NEAREST_FALLBACK = "NEAREST_FALLBACK"

_EPS = 1e-9


class SpeedSample(NamedTuple):
    t: float
    speed_kmh: Optional[float]
    rpm: Optional[float] = None
    gear: Optional[float] = None
    throttle: Optional[float] = None
    brake: Optional[float] = None


class Integration(NamedTuple):
    distance_m: float
    n: int
    fresh: bool
    reason: str


class Region(NamedTuple):
    lo_m: float
    hi_m: float
    half_width_m: float
    w: float


class Selection(NamedTuple):
    index: Optional[int]
    mode: str
    integration: Optional[Integration]
    region: Optional[Region]
    reason: str


def _finite(x) -> bool:
    return x is not None and math.isfinite(x)


def _valid(s: SpeedSample) -> bool:
    v = s.speed_kmh
    if not _finite(s.t) or v is None or not math.isfinite(v):
        return False
    if not 0.0 <= v <= MAX_SPEED_KMH:
        return False
    return not any(c is not None and c > MAX_PERCENT for c in (s.throttle, s.brake))


def _key(s: SpeedSample) -> tuple:
    return (s.speed_kmh, s.rpm, s.gear, s.throttle, s.brake)


def _held_overlap(valid: list, ta: float, tb: float) -> bool:
    start = 0
    for i in range(1, len(valid) + 1):
        if i < len(valid) and _key(valid[i]) == _key(valid[start]):
            continue
        first, last = valid[start], valid[i - 1]
        if (first.speed_kmh > 0 and last.t - first.t >= HELD_RUN_S - _EPS
                and last.t > ta and first.t < tb):
            return True
        start = i
    return False


def _gap_inside(valid: list, ta: float, tb: float) -> bool:
    return any(b.t - a.t > MAX_GAP_S + _EPS and b.t > ta and a.t < tb
               for a, b in zip(valid, valid[1:]))


def _staleness(valid: list, ta: float, tb: float) -> str:
    if not valid:
        return "no valid speed samples"
    if min(abs(s.t - ta) for s in valid) > TEL_JOIN_S + _EPS:
        return "no valid sample near the start of the interval"
    if min(abs(s.t - tb) for s in valid) > END_JOIN_S + _EPS:
        return "no valid sample near the end of the interval"
    if _gap_inside(valid, ta, tb):
        return "gap between valid samples inside the interval"
    if _held_overlap(valid, ta, tb):
        return "held telemetry overlaps the interval"
    return ""


def _distance(valid: list, ta: float, tb: float) -> float:
    ts = np.array([s.t for s in valid], dtype=float)
    vs = np.array([s.speed_kmh for s in valid], dtype=float) / 3.6
    inner = ts[(ts > ta) & (ts < tb)]
    grid = np.concatenate([[ta], inner, [tb]])
    v = np.interp(grid, ts, vs)
    return float(np.sum(0.5 * (v[1:] + v[:-1]) * np.diff(grid)))


def travelled(samples: Sequence[SpeedSample], ta: float, tb: float) -> float:
    valid = sorted((s for s in samples if _valid(s)), key=lambda s: s.t)
    return _distance(valid, ta, tb) if valid else 0.0


def integrate(samples: Sequence[SpeedSample], ta: float, tb: float) -> Integration:
    span = tb - ta
    if not (math.isfinite(span) and 0.0 < span <= MAX_INTERVAL_S):
        return Integration(0.0, 1, False, "interval outside (0, 20] seconds")
    valid = sorted((s for s in samples if _valid(s)), key=lambda s: s.t)
    n = max(1, sum(1 for s in valid if ta < s.t <= tb))
    reason = _staleness(valid, ta, tb)
    if reason:
        return Integration(0.0, n, False, reason)
    return Integration(_distance(valid, ta, tb), n, True, "")


def region_for(integration: Integration) -> Region:
    d = integration.distance_m
    w = min(W_MAX, max(W_MIN_REL, W_MAX / math.sqrt(integration.n)))
    h = max(W_MIN_M, w * d)
    return Region(max(-BACK_M, d - h), d + h, h, w)


def _wrapped(stations, s_prev: float, length: float) -> np.ndarray:
    half = length / 2.0
    return ((np.asarray(stations, dtype=float) - s_prev + half) % length) - half


def in_region(stations, s_prev: float, region: Region, length: float) -> np.ndarray:
    d = _wrapped(stations, s_prev, length)
    return (d >= region.lo_m - _EPS) & (d <= region.hi_m + _EPS)


def in_window_a(stations, s_prev: float, length: float) -> np.ndarray:
    d = _wrapped(stations, s_prev, length)
    return (d >= -WINDOW_BACK_M - _EPS) & (d <= WINDOW_FWD_M + _EPS)


def _argmin_in(distances: np.ndarray, mask: np.ndarray) -> int:
    return int(np.where(mask, distances, np.inf).argmin())


def _window_a(stations, distances, s_prev, t_prev, t, length, nearest, integration, region, why):
    if t - t_prev <= WINDOW_FRESH_S + _EPS:
        mask = in_window_a(stations, s_prev, length)
        if mask.any():
            return Selection(_argmin_in(distances, mask), WINDOW_A, integration, region, why)
    return Selection(nearest, NEAREST_FALLBACK, integration, region, why)


def select(stations, distances, s_prev, t_prev, t, samples, length: float) -> Selection:
    stations = np.asarray(stations, dtype=float)
    distances = np.asarray(distances, dtype=float)
    if len(stations) == 0:
        return Selection(None, NEAREST, None, None, "no candidates")
    nearest = int(distances.argmin())
    if len(stations) == 1 or not (_finite(s_prev) and _finite(t_prev) and _finite(t)):
        return Selection(nearest, NEAREST, None, None, "no previous fix or single candidate")
    integration = integrate(samples, t_prev, t)
    if not integration.fresh:
        return _window_a(stations, distances, s_prev, t_prev, t, length, nearest,
                         integration, None, integration.reason)
    region = region_for(integration)
    mask = in_region(stations, s_prev, region, length)
    if mask[nearest]:
        return Selection(nearest, NEAREST_IN_REGION, integration, region, "")
    if mask.any():
        return Selection(_argmin_in(distances, mask), INTEGRATED, integration, region, "")
    return _window_a(stations, distances, s_prev, t_prev, t, length, nearest,
                     integration, region, "no candidate inside the integrated region")
