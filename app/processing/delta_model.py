from __future__ import annotations

import bisect
import heapq
import math
from typing import Callable, NamedTuple, Optional

import numpy as np

from app.processing.normal_projection import NormalProjector
from app.processing.speed_integration import MAX_INTERVAL_S, TEL_JOIN_S, SpeedSample

MODEL_VERSION = "gnone_r02-1"

CELL_PER_S = 50.0
DT_CELL_MAX = 30
CELL_MIN = 30
E_CLIP_MS = 1000
NAN_DT_S = 9.0

GRID_M = 10.0
BAND_M = 12.0
POS_GAP_S = 1.0
CD_GAP_S = 0.7
STALE_KMH = 10.0
ANCHOR_DTN_S = 2.0
WAIT_S = 2.0
GAIN = 0.2
RESUME_GAIN = 0.2
DT_GRID = 0.01
RUN_GAP_S = float('inf')

GOOD, STALE, INVALID, ZERO = 0, 1, 2, 3

_TRIM_VERTICES = 1500
_TRIM_KEEP = 1000
_TRIM_CD = 4000
_TRIM_CD_KEEP = 2500
_TRIM_SAMPLES = 2000
_TRIM_SAMPLES_KEEP = 1200
_TRIM_OUTAGE_S = 300.0

Cells = dict


def _cell(dt) -> int:
    if dt is None or dt != dt:
        dt = NAN_DT_S
    x = dt * CELL_PER_S
    if x != x:
        x = NAN_DT_S * CELL_PER_S
    x = min(max(x, 0.0), float(DT_CELL_MAX))
    return int(round(x))


def cell_key(dt_prev, dt_next) -> tuple:
    return _cell(dt_prev), _cell(dt_next)


def hist_count(h: dict) -> int:
    return int(sum(h.values()))


def hist_median(h: dict) -> Optional[float]:
    n = hist_count(h)
    if n <= 0:
        return None
    lo_rank = (n + 1) // 2
    hi_rank = n // 2 + 1 if n % 2 == 0 else lo_rank
    lo: Optional[float] = None
    hi: Optional[float] = None
    run = 0
    for value in sorted(h):
        run += h[value]
        if lo is None and run >= lo_rank:
            lo = value
        if run >= hi_rank:
            hi = value
            break
    assert lo is not None and hi is not None
    return (lo + hi) / 2.0


def merge_cells(*parts) -> Cells:
    out: Cells = {}
    for cells in parts:
        for key, h in cells.items():
            dst = out.setdefault(key, {})
            for value, count in h.items():
                dst[value] = dst.get(value, 0) + count
    return out


def cells_from_json(cells_json: Optional[dict]) -> Cells:
    out: Cells = {}
    for key, entry in (cells_json or {}).items():
        a, b = key.split(",")
        out[(int(a), int(b))] = {int(v): int(c) for v, c in entry["h"].items()}
    return out


def cells_to_json(cells: Cells) -> dict:
    out = {}
    for (a, b) in sorted(cells):
        h = cells[(a, b)]
        out[f"{a},{b}"] = {"n": hist_count(h), "h": {str(v): int(h[v]) for v in sorted(h)}}
    return out


class TimingTable:
    def __init__(self, cells: Optional[Cells] = None):
        self._t2: dict = {}
        self._t1: dict = {}
        self.samples = 0
        by_b: dict = {}
        for (a, b), h in (cells or {}).items():
            n = hist_count(h)
            self.samples += n
            dst = by_b.setdefault(b, {})
            for value, count in h.items():
                dst[value] = dst.get(value, 0) + count
            if n >= CELL_MIN:
                self._t2[(a, b)] = hist_median(h)
        for b, h in by_b.items():
            if hist_count(h) >= CELL_MIN:
                self._t1[b] = hist_median(h)
        values = list(self._t2.values()) + list(self._t1.values())
        self.max_abs_ms = max((abs(v) for v in values), default=0.0)

    def correction_ms(self, dt_prev, dt_next) -> float:
        a, b = cell_key(dt_prev, dt_next)
        v = self._t2.get((a, b))
        if v is not None:
            return float(v)
        return float(self._t1.get(b, 0.0))


class Track:
    def __init__(self, points_m, sf_m, s1_m, s2_m, calibration):
        self.projector = NormalProjector(points_m)
        self.length = self.projector.length
        self.sf = float(sf_m)
        self.s1 = (float(s1_m) - self.sf) % self.length
        self.s2 = (float(s2_m) - self.sf) % self.length
        theta = math.radians(calibration["rotation_deg"])
        self._cos = math.cos(theta)
        self._sin = math.sin(theta)
        self._scale = float(calibration["scale"])
        self._tx = float(calibration["tx"])
        self._ty = float(calibration["ty"])
        grid = np.append(np.arange(0.0, self.length, GRID_M), self.length)
        self.grid_count = len(grid)
        self.eval_stations = np.concatenate([grid, [self.s1, self.s2]])

    def calibrate(self, x, y) -> tuple:
        px, py = x / 10.0, y / 10.0
        return (self._scale * (self._cos * px - self._sin * py) + self._tx,
                self._scale * (self._sin * px + self._cos * py) + self._ty)

    def project(self, cxy, prev_station, dt, t_prev=None, t=None, samples=None) -> tuple:
        f = np.array(cxy, dtype=float)
        if samples is None:
            r = self.projector.project(f, prev_station, dt)
        else:
            r, _ = self.projector.project_with_samples(f, prev_station, t_prev, t, samples)
        return float(r.station), float(r.offset)

    def lap_station(self, u: float) -> float:
        return (u - self.sf) % self.length


class FixTracker:
    def __init__(self):
        self.prev_station: Optional[float] = None
        self.t_prev: Optional[float] = None

    def project(self, project_fn: Callable, cxy, t: float, samples_fn: Optional[Callable] = None):
        if self.prev_station is None or self.t_prev is None:
            return project_fn(cxy, None, None)
        if samples_fn is None:
            return project_fn(cxy, self.prev_station, t - self.t_prev)
        return project_fn(cxy, self.prev_station, t - self.t_prev, t_prev=self.t_prev, t=t,
                          samples=samples_fn(self.t_prev, t))

    def accept(self, station: float, t: float) -> None:
        self.prev_station = station
        self.t_prev = t

    def reset(self) -> None:
        self.prev_station = None
        self.t_prev = None


class Fix:
    __slots__ = ("t", "x", "y", "u", "station", "offset", "code", "unwrapped", "dt_prev", "dt_next")

    def __init__(self, t, x, y, u, station, offset, code, unwrapped):
        self.t = t
        self.x = x
        self.y = y
        self.u = u
        self.station = station
        self.offset = offset
        self.code = code
        self.unwrapped = unwrapped
        self.dt_prev = math.nan
        self.dt_next = math.nan


class AnchorOut(NamedTuple):
    t: float
    tk: float
    lap: int
    station: float
    elapsed_ms: Optional[float]
    snapped: bool
    resumed: bool


class LapRecord:
    __slots__ = ("lap", "el_t", "t0_interp")

    def __init__(self, lap: int, size: int):
        self.lap = lap
        self.el_t = np.full(size, np.nan)
        self.t0_interp = False

    @property
    def t0(self) -> Optional[float]:
        v = float(self.el_t[0])
        return v if math.isfinite(v) else None

    def elapsed_ms(self) -> Optional[np.ndarray]:
        t0 = self.t0
        if t0 is None:
            return None
        return (self.el_t - t0) * 1000.0


class _CarData:
    def __init__(self):
        self.t: list = []
        self.v: list = []
        self.d: list = []

    @property
    def frontier(self) -> float:
        return self.t[-1] if self.t else -math.inf

    def add(self, t: float, v: float) -> None:
        if self.t:
            d = self.d[-1] + 0.5 * (self.v[-1] + v) * (t - self.t[-1])
        else:
            d = 0.0
        self.t.append(t)
        self.v.append(v)
        self.d.append(d)
        if len(self.t) > _TRIM_CD:
            cut = len(self.t) - _TRIM_CD_KEEP
            del self.t[:cut], self.v[:cut], self.d[:cut]

    def distance(self, x: float) -> Optional[float]:
        if not self.t:
            return None
        n = len(self.t)
        if n == 1 or x <= self.t[0]:
            return self.d[0]
        if x >= self.t[-1]:
            return self.d[-1]
        j = bisect.bisect_right(self.t, x) - 1
        span = self.t[j + 1] - self.t[j]
        vx = self.v[j] + ((x - self.t[j]) / span if span > 0 else 0.0) * (self.v[j + 1] - self.v[j])
        return self.d[j] + 0.5 * (self.v[j] + vx) * (x - self.t[j])

    def distance_array(self, xs) -> np.ndarray:
        xs = np.asarray(xs, dtype=float)
        i0, i1 = _window(self.t, float(xs.min()), float(xs.max()))
        return distance_at(np.array(self.t[i0:i1]), np.array(self.v[i0:i1]), np.array(self.d[i0:i1]), xs)


def _window(keys: list, lo: float, hi: float) -> tuple:
    n = len(keys)
    i0 = max(bisect.bisect_left(keys, lo) - 1, 0)
    i1 = min(bisect.bisect_right(keys, hi) + 1, n)
    if i1 - i0 < 2:
        i0 = max(i1 - 2, 0)
        i1 = min(i0 + 2, n)
    return i0, i1


def cumulative_distance(t: np.ndarray, v: np.ndarray) -> np.ndarray:
    t = np.asarray(t, dtype=float)
    v = np.asarray(v, dtype=float)
    if len(t) == 0:
        return np.zeros(0)
    return np.concatenate([[0.0], np.cumsum(0.5 * (v[1:] + v[:-1]) * np.diff(t))])


def distance_at(t: np.ndarray, v: np.ndarray, d: np.ndarray, xs) -> np.ndarray:
    xs = np.asarray(xs, dtype=float)
    if len(t) == 1:
        return np.full(len(xs), d[0])
    j = np.clip(np.searchsorted(t, xs, side="right") - 1, 0, len(t) - 2)
    dt = t[j + 1] - t[j]
    frac = np.where(dt > 0, (xs - t[j]) / np.where(dt > 0, dt, 1.0), 0.0)
    vx = v[j] + frac * (v[j + 1] - v[j])
    out = d[j] + 0.5 * (v[j] + vx) * (xs - t[j])
    out = np.where(xs <= t[0], d[0], out)
    return np.where(xs >= t[-1], d[-1], out)


class _Outages:
    def __init__(self, keep_log: bool = False):
        self.starts: list = []
        self.ends: list = []
        self.log: Optional[list] = [] if keep_log else None

    def add(self, a: float, b: float, kind: str) -> None:
        if self.log is not None:
            self.log.append((a, b, kind))
        i = bisect.bisect_left(self.starts, a)
        lo = i - 1 if (i > 0 and a <= self.ends[i - 1]) else i
        hi = i
        while hi < len(self.starts) and self.starts[hi] <= b:
            hi += 1
        if lo == hi:
            self.starts.insert(i, a)
            self.ends.insert(i, b)
            return
        na = min(a, self.starts[lo])
        nb = max(b, self.ends[hi - 1])
        self.starts[lo:hi] = [na]
        self.ends[lo:hi] = [nb]

    def inside(self, t: float) -> bool:
        j = bisect.bisect_left(self.starts, t) - 1
        return j >= 0 and t < self.ends[j]

    def overlaps(self, ta: float, tb: float) -> bool:
        j = bisect.bisect_left(self.starts, tb) - 1
        return j >= 0 and self.ends[j] > ta

    def start_after(self, x: float) -> Optional[float]:
        i = bisect.bisect_right(self.ends, x)
        return self.starts[i] if i < len(self.starts) else None

    def trim(self, before: float) -> None:
        i = bisect.bisect_left(self.ends, before)
        if i > 0:
            del self.starts[:i], self.ends[:i]


class _Run:
    __slots__ = ("X", "D", "t", "tk", "XS", "carry")

    def __init__(self, X, D, t, tk, XS):
        self.X = X
        self.D = D
        self.t = t
        self.tk = tk
        self.XS = XS
        self.carry = -math.inf


def _lin(x: float, xs: list, ys: list) -> float:
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    j = bisect.bisect_right(xs, x) - 1
    span = xs[j + 1] - xs[j]
    return ys[j] + (x - xs[j]) / span * (ys[j + 1] - ys[j]) if span > 0 else ys[j]


def time_at(xm: np.ndarray, tf: np.ndarray, g: np.ndarray) -> np.ndarray:
    j = np.clip(np.searchsorted(xm, g, side="left"), 1, len(xm) - 1)
    x0 = xm[j - 1]
    x1 = xm[j]
    f = np.where(x1 > x0, (g - x0) / np.where(x1 > x0, x1 - x0, 1.0), 0.0)
    t = tf[j - 1] + np.clip(f, 0.0, 1.0) * (tf[j] - tf[j - 1])
    return np.where((g < xm[0]) | (g > xm[-1]), np.nan, t)


def _time_grid(a: float, b: float) -> np.ndarray:
    if b <= a:
        return np.array([a])
    return np.append(np.arange(a, b, DT_GRID), b)


class CarModel:
    def __init__(self, track: Track, table: Optional[TimingTable] = None, k_path: float = 1.0,
                 project: Optional[Callable] = None, filter_enabled: bool = True,
                 fix_sink: Optional[Callable] = None, keep_intervals: bool = False,
                 cd_sink: Optional[Callable] = None):
        self._track = track
        self._table = table or TimingTable()
        self._k = float(k_path)
        self._project = project or track.project
        self._use_samples = project is None
        self._filter = filter_enabled
        self._fix_sink = fix_sink
        self._cd_sink = cd_sink
        self._length = track.length
        self._eval = track.eval_stations
        self._horizon = self._table.max_abs_ms / 1000.0
        self._tracker = FixTracker()
        self._cd = _CarData()
        self._sp_t: list = []
        self._sp: list = []
        self._outages = _Outages(keep_intervals)
        self._on_track = False
        self._snap_pending = False
        self._now = -math.inf
        self._last_valid_kmh = 0.0
        self._last_raw_t: Optional[float] = None
        self._prev_xy: Optional[tuple] = None
        self._prev_code = GOOD
        self._b_start = 0.0
        self._c_start = 0.0
        self._held: Optional[Fix] = None
        self._st_prev: Optional[float] = None
        self._u_prev: Optional[float] = None
        self._v_t: list = []
        self._v_U: list = []
        self._v_lam: list = []
        self._v_x = 0.0
        self._v_y = 0.0
        self._samples_t: list = []
        self._max_released = -math.inf
        self._heap: list = []
        self._seq = 0
        self._run: Optional[_Run] = None
        self.laps: dict = {}
        self._closed: list = []
        self._closed_upto = -(10 ** 9)

    @property
    def intervals(self) -> list:
        return list(self._outages.log or [])

    def on_status(self, t: float, on_track: bool, rejoined: bool = False) -> list:
        self._advance(t)
        if rejoined:
            self._snap_pending = True
        self._on_track = bool(on_track)
        return self._pump()

    def _add_sample(self, t: float, speed_kmh: float, throttle, brake) -> None:
        self._sp_t.append(t)
        self._sp.append(SpeedSample(t, speed_kmh, None, None, throttle, brake))
        if len(self._sp_t) > _TRIM_CD:
            cut = len(self._sp_t) - _TRIM_CD_KEEP
            del self._sp_t[:cut], self._sp[:cut]

    def _window_samples(self, ta: float, tb: float) -> list:
        if tb - ta > MAX_INTERVAL_S:
            return []
        i0 = bisect.bisect_left(self._sp_t, ta - TEL_JOIN_S)
        i1 = bisect.bisect_right(self._sp_t, tb + TEL_JOIN_S)
        return self._sp[i0:i1]

    def on_cardata(self, t: float, speed_kmh, throttle, brake) -> list:
        self._advance(t)
        if self._cardata_valid(speed_kmh, throttle, brake):
            if not self._cd.t or t > self._cd.t[-1]:
                if self._cd.t and t - self._cd.t[-1] > CD_GAP_S:
                    self._outages.add(self._cd.t[-1], t, "t")
                self._cd.add(t, float(speed_kmh) / 3.6)
                self._add_sample(t, float(speed_kmh), throttle, brake)
                self._last_valid_kmh = float(speed_kmh)
                if self._cd_sink is not None:
                    self._cd_sink(t, float(speed_kmh))
        return self._pump()

    def on_position(self, t: float, x, y) -> list:
        self._advance(t)
        if self._last_raw_t is not None and t <= self._last_raw_t:
            return []
        if self._last_raw_t is not None and t - self._last_raw_t > POS_GAP_S:
            self._outages.add(self._last_raw_t, t, "a")
        fix = None
        code = ZERO
        if x is not None and y is not None and not (x == 0 and y == 0):
            fix = self._intake(t, x, y)
            code = fix.code
        self._track_runs(code, t)
        self._last_raw_t = t
        if fix is not None and code in (GOOD, INVALID):
            self._neighbour(fix)
        return self._pump()

    def flush(self) -> list:
        if self._held is not None:
            h, self._held = self._held, None
            self._release(h)
        return self._pump()

    def pop_closed_laps(self) -> list:
        out, self._closed = self._closed, []
        return out

    def open_laps(self) -> list:
        return [self.laps[k] for k in sorted(self.laps)]

    def _advance(self, t: float) -> None:
        if t > self._now:
            self._now = t

    def _cardata_valid(self, speed, throttle, brake) -> bool:
        if speed is None or speed != speed:
            return False
        if (throttle is not None and throttle == throttle and throttle > 100) or \
                (brake is not None and brake == brake and brake > 100):
            return False
        return not (speed == 0 and self._on_track)

    def _intake(self, t, x, y) -> Fix:
        cxy = self._track.calibrate(x, y)
        samples_fn = self._window_samples if self._use_samples else None
        u, offset = self._tracker.project(self._project, cxy, t, samples_fn)
        station = self._track.lap_station(u) if math.isfinite(u) else math.nan
        invalid = (not math.isfinite(station)) or (not math.isfinite(offset)) or abs(offset) > BAND_M
        dup = self._prev_xy == (x, y)
        self._prev_xy = (x, y)
        stale = (not invalid) and dup and self._on_track and self._last_valid_kmh > STALE_KMH
        code = INVALID if invalid else (STALE if stale else GOOD)
        if code == GOOD:
            self._tracker.accept(u, t)
        unwrapped = self._unwrap(station)
        fix = Fix(t, cxy[0], cxy[1], u, station, offset, code, unwrapped)
        if self._fix_sink is not None:
            self._fix_sink(fix)
        return fix

    def _unwrap(self, station: float) -> float:
        if not math.isfinite(station):
            return math.nan
        half = self._length / 2.0
        if self._st_prev is None:
            self._u_prev = station
        else:
            self._u_prev += ((station - self._st_prev + half) % self._length) - half
        self._st_prev = station
        return self._u_prev

    def _track_runs(self, code: int, t: float) -> None:
        prev = self._prev_code
        first = self._last_raw_t is None
        before = t - 0.001 if first or self._last_raw_t is None else self._last_raw_t
        if prev == STALE and code != STALE:
            self._outages.add(self._b_start, t, "b")
        if prev >= INVALID and code < INVALID:
            self._outages.add(self._c_start, t, "c")
        if code == STALE and prev != STALE:
            self._b_start = before
        if code >= INVALID and prev < INVALID:
            self._c_start = before
        self._prev_code = code

    def _neighbour(self, fix: Fix) -> None:
        h = self._held
        if h is not None:
            dt = fix.t - h.t
            h.dt_next = dt
            fix.dt_prev = dt
            self._release(h)
        self._held = fix

    def _release(self, f: Fix) -> None:
        if not self._filter:
            return
        self._samples_t.append(f.t)
        if len(self._samples_t) > _TRIM_SAMPLES:
            del self._samples_t[:len(self._samples_t) - _TRIM_SAMPLES_KEEP]
        if f.t > self._max_released:
            self._max_released = f.t
        if f.code != GOOD:
            return
        self._add_vertex(f)
        if math.isfinite(f.dt_next) and f.dt_next <= ANCHOR_DTN_S:
            tk = f.t + self._table.correction_ms(f.dt_prev, f.dt_next) / 1000.0
            heapq.heappush(self._heap, (tk, self._seq, f))
            self._seq += 1
        self._outages.trim(f.t - _TRIM_OUTAGE_S)

    def _add_vertex(self, f: Fix) -> None:
        if self._v_t and (f.unwrapped <= self._v_U[-1] or f.t <= self._v_t[-1]):
            return
        if self._v_t:
            lam = self._v_lam[-1] + math.hypot(f.x - self._v_x, f.y - self._v_y) + 1e-6
        else:
            lam = 0.0
        self._v_t.append(f.t)
        self._v_U.append(f.unwrapped)
        self._v_lam.append(lam)
        self._v_x, self._v_y = f.x, f.y
        if len(self._v_t) > _TRIM_VERTICES:
            cut = len(self._v_t) - _TRIM_KEEP
            del self._v_t[:cut], self._v_U[:cut], self._v_lam[:cut]

    def _pump(self) -> list:
        out: list = []
        if not self._filter:
            return out
        while self._heap:
            tk, _, f = self._heap[0]
            if tk > self._max_released - self._horizon:
                break
            state = self._ready(f, tk)
            if state is None:
                break
            heapq.heappop(self._heap)
            if state:
                res = self._process_anchor(f, tk)
                if res is not None:
                    out.append(res)
        return out

    def _ready(self, f: Fix, tk: float) -> Optional[bool]:
        fr = self._cd.frontier
        if fr >= max(f.t, tk):
            return not self._outages.inside(f.t)
        gap = self._now - fr
        if f.t > fr and gap > CD_GAP_S:
            return False
        if gap > WAIT_S:
            return False
        return None

    def _station_of(self, x: float) -> float:
        lam, u = self._v_lam, self._v_U
        n = len(lam)
        if n < 2:
            return math.nan
        if x > lam[-1]:
            return u[-1] + (u[-1] - u[-2]) / max(lam[-1] - lam[-2], 1e-6) * (x - lam[-1])
        if x < lam[0]:
            return u[0] + (u[1] - u[0]) / max(lam[1] - lam[0], 1e-6) * (x - lam[0])
        return _lin(x, lam, u)

    def _stations(self, x) -> np.ndarray:
        x = np.atleast_1d(np.asarray(x, dtype=float))
        lam, u = self._v_lam, self._v_U
        if len(lam) < 2:
            return np.full(len(x), np.nan)
        i0, i1 = _window(lam, float(x.min()), float(x.max()))
        wl = np.array(lam[i0:i1])
        wu = np.array(u[i0:i1])
        out = np.interp(x, wl, wu)
        hi = x > lam[-1]
        if hi.any():
            slope = (u[-1] - u[-2]) / max(lam[-1] - lam[-2], 1e-6)
            out = np.where(hi, u[-1] + slope * (x - lam[-1]), out)
        lo = x < lam[0]
        if lo.any():
            slope = (u[1] - u[0]) / max(lam[1] - lam[0], 1e-6)
            out = np.where(lo, u[0] + slope * (x - lam[0]), out)
        return out

    def _process_anchor(self, f: Fix, tk: float) -> Optional[AnchorOut]:
        if len(self._v_t) < 2:
            return None
        Dk = self._cd.distance(tk)
        if Dk is None:
            return None
        meas = _lin(f.unwrapped, self._v_U, self._v_lam)
        run = self._run
        snapped = resumed = False
        if run is None or self._snap_pending or tk - run.tk > RUN_GAP_S:
            snapped = True
            self._snap_pending = False
            if run is not None:
                self._finish_tail(run)
            X = meas
        else:
            resumed = self._outages.overlaps(run.t, f.t)
            p = run.X + self._k * (Dk - run.D)
            X = p + (RESUME_GAIN if resumed else GAIN) * (meas - p)
            if resumed:
                self._finish_tail(run)
        XS = self._station_of(X)
        if not math.isfinite(XS):
            return None
        if run is not None and not snapped:
            if resumed:
                self._interpolate_crossings(run, tk, Dk, XS)
            else:
                self._finish_piece(run, tk, Dk, X)
        new = _Run(X, Dk, f.t, tk, XS)
        if run is not None and not snapped and not resumed:
            new.carry = run.carry
        self._run = new
        return self._result(f, tk, XS, snapped, resumed)

    def _result(self, f: Fix, tk: float, XS: float, snapped: bool, resumed: bool) -> AnchorOut:
        lap = int(math.floor(XS / self._length))
        self._close_before(lap)
        rec = self.laps.get(lap)
        t0 = rec.t0 if rec is not None else None
        elapsed = (tk - t0) * 1000.0 if t0 is not None else None
        return AnchorOut(f.t, tk, lap, XS - lap * self._length, elapsed, snapped, resumed)

    def _close_before(self, lap: int) -> None:
        for key in [k for k in self.laps if k < lap]:
            self._closed.append(self.laps.pop(key))
            self._closed_upto = max(self._closed_upto, key)

    def _lap(self, lap: int) -> LapRecord:
        rec = self.laps.get(lap)
        if rec is None:
            rec = self.laps[lap] = LapRecord(lap, len(self._eval))
        return rec

    def _finish_piece(self, run: _Run, tk: float, Dk: float, X: float) -> None:
        tfs = _time_grid(run.tk, tk)
        if len(tfs) < 2:
            return
        Ds = self._cd.distance_array(tfs)
        xi = np.interp(Ds, np.array([run.D, Dk + 1e-9]), np.array([run.X, X]))
        if tk - run.tk > WAIT_S:
            nxt = np.searchsorted(np.asarray(self._samples_t), tfs, side="left")
            idx = np.clip(nxt, 0, len(self._samples_t) - 1)
            tcs = np.asarray(self._samples_t)[idx] if self._samples_t else tfs
            ext = (tk - tcs) > WAIT_S
            xi = np.where(ext, run.X + self._k * (Ds - run.D), xi)
        self._fill_from(run, xi, tfs)

    def _finish_tail(self, run: _Run) -> None:
        start = self._outages.start_after(run.t)
        t_e = run.tk if start is None else max(run.tk, min(start, run.tk + WAIT_S))
        tfs = _time_grid(run.tk, t_e)
        if len(tfs) < 2:
            return
        Ds = self._cd.distance_array(tfs)
        self._fill_from(run, run.X + self._k * (Ds - run.D), tfs)

    def _fill_from(self, run: _Run, xi: np.ndarray, tfs: np.ndarray) -> None:
        xs = np.nan_to_num(self._stations(xi), nan=-1e9)
        xs = np.maximum.accumulate(np.concatenate([[run.carry], xs]))[1:]
        run.carry = float(xs[-1])
        self._fill(xs, tfs)

    def _fill(self, xs: np.ndarray, tfs: np.ndarray) -> None:
        lo, hi = float(xs[0]), float(xs[-1])
        if not (hi >= lo) or lo < -1e8:
            return
        L = self._length
        for m in range(int(math.floor((lo - L) / L)), int(math.floor(hi / L)) + 1):
            if m <= self._closed_upto:
                continue
            g = m * L + self._eval
            sel = (g >= lo) & (g <= hi)
            if not sel.any():
                continue
            rec = self._lap(m)
            sel &= np.isnan(rec.el_t)
            if sel.any():
                rec.el_t[sel] = time_at(xs, tfs, g[sel])

    def _interpolate_crossings(self, run: _Run, tk: float, Dk: float, XS: float) -> None:
        if not XS > run.XS:
            return
        L = self._length
        tg = _time_grid(run.tk, tk)
        Dg = self._cd.distance_array(tg)
        for m in range(int(math.floor(run.XS / L)) + 1, int(math.floor(XS / L)) + 1):
            if m <= self._closed_upto:
                continue
            rec = self._lap(m)
            if math.isfinite(rec.el_t[0]):
                continue
            fr = (m * L - run.XS) / (XS - run.XS)
            Dz = run.D + fr * (Dk - run.D)
            rec.el_t[0] = float(np.interp(Dz, Dg, tg))
            rec.t0_interp = True


def _fill_interp(x: np.ndarray, st: np.ndarray) -> np.ndarray:
    f = np.isfinite(x)
    if f.sum() < 2:
        return x
    o = np.argsort(st[f], kind="stable")
    return np.interp(st, st[f][o], x[f][o])


class ReferenceCurve:
    def __init__(self, stations: np.ndarray, ac: np.ndarray, lap_ms: float):
        self.stations = stations
        self.ac = ac
        self.lap_ms = float(lap_ms)

    def at(self, station: float) -> float:
        return float(np.interp(station, self.stations, self.ac))


def reference_curve(track: Track, elapsed_ms, sector1_ms, sector2_ms, lap_ms,
                    b1_ms: float = 0.0, b2_ms: float = 0.0) -> Optional[ReferenceCurve]:
    if elapsed_ms is None or sector1_ms is None or sector2_ms is None or not lap_ms:
        return None
    st = track.eval_stations
    ng = track.grid_count
    e = np.asarray(elapsed_ms, dtype=float).copy()
    for idx, val in ((ng - 1, lap_ms), (ng, sector1_ms + b1_ms), (ng + 1, sector1_ms + sector2_ms + b2_ms)):
        if not np.isfinite(e[idx]):
            e[idx] = val
    e = _fill_interp(e, st)
    if not np.all(np.isfinite(e[[ng - 1, ng, ng + 1]])):
        return None
    knots_s = np.array([0.0, track.s1, track.s2, track.length])
    knots_c = np.array([0.0, sector1_ms + b1_ms - e[ng], sector1_ms + sector2_ms + b2_ms - e[ng + 1],
                        lap_ms - e[ng - 1]])
    ac = e + np.interp(st, knots_s, knots_c)
    order = np.argsort(st, kind="stable")
    return ReferenceCurve(st[order], ac[order], lap_ms)


def delta_ms(ref: Optional[ReferenceCurve], anchor: AnchorOut) -> Optional[float]:
    if ref is None or anchor.elapsed_ms is None:
        return None
    return float(anchor.elapsed_ms - ref.at(anchor.station))
