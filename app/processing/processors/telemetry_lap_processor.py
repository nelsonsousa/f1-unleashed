from __future__ import annotations

import bisect
import logging
import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import numpy as np

from app import analysis
from app.processing.message_bus import SessionMessageBus
from app.processing.normal_projection import NormalProjector
from app.processing.processors.base import Processor
from app.processing.processors.live_telemetry_processor import valid_car
from app.processing.speed_integration import (
    MAX_INTERVAL_S,
    SpeedSample,
    integrate,
    travelled,
)
from app.services.track_calibration import load_centreline_points_m
from app.trackmap_core.geometry import Centreline

logger = logging.getLogger(__name__)

POS_GAP_S = 2.5
MAP_RETRY = timedelta(seconds=5)
SIGHT_PRE_S = 5.0
SIGHT_POST_S = 20.0
MISSED_PRE_S = 20.0
MISSED_POST_S = 5.0
DEDUP_S = 5.0
PIT_MERGE_S = 30.0
EDGE_SKIP_S = 8.0
MIN_COVERAGE = 0.5
MISSED_SKIP_S = 5.0
ALIVE_S = 60.0
HINT_TOLERANCE = 1
WRAP_DEDUP_S = 10.0
TEL_OUTAGE_S = 5.0
FIX_CAP = 2000
FIX_KEEP = 500
TEL_CAP = 4000
TEL_KEEP = 2500
ELIGIBLE = ("TRACK", "CHECKERED")

PENDING = "pending"
CONFIRMED = "confirmed"
PHANTOM = "phantom"
ABSORBED = "absorbed"
SEAM_SOURCES = ("position", "integrated", "timing")
CROSSING_SOURCES = ("position", "integrated")
RACE_TYPES = ("race", "sprint")
LIGHT_PRE_S = 5.0
LIGHT_POST_S = 5.0
PQ_TYPES = ("practice", "qualifying")
SLOW_FRACTION = 0.15
SLOW_MIN_SAMPLES = 4
SLOW_MIN_SPAN_MS = 2000


@dataclass
class _Fix:
    t: float
    dp: float
    dt_prev: float = math.nan
    dt_next: float = math.nan


@dataclass
class _Sample:
    t: float
    tel: SpeedSample
    rpm: Any = None
    gear: Any = None


@dataclass
class _Placed:
    t: float
    u: float
    fallback: bool
    tel: SpeedSample
    rpm: Any
    gear: Any
    pos_ms: Optional[int]
    eligible: bool
    off_band: bool


@dataclass
class _Boundary:
    t: float
    source: str
    state: str = PENDING


@dataclass
class _Car:
    num: str
    held: Optional[_Fix] = None
    fix_t: list = field(default_factory=list)
    fix_u: list = field(default_factory=list)
    off_t: list = field(default_factory=list)
    reckoned: Optional[tuple] = None
    u: Optional[float] = None
    last_rel_t: float = -math.inf
    pending: deque = field(default_factory=deque)
    tel_t: list = field(default_factory=list)
    tel: list = field(default_factory=list)
    placed: list = field(default_factory=list)
    placed_t: list = field(default_factory=list)
    status_t: list = field(default_factory=list)
    status_v: list = field(default_factory=list)
    hints: list = field(default_factory=list)
    painted: set = field(default_factory=set)
    lit_t: list = field(default_factory=list)
    lit_g: list = field(default_factory=list)
    laps_seen: Optional[int] = None
    last_tel_t: Optional[float] = None
    wraps: list = field(default_factory=list)
    bounds: list = field(default_factory=list)
    outages: list = field(default_factory=list)
    emitted: dict = field(default_factory=dict)
    signatures: dict = field(default_factory=dict)
    started: Optional[tuple] = None
    dirty: bool = False
    due: float = math.inf
    lap_ref: dict = field(default_factory=dict)
    ref: Optional[tuple] = None
    ref_dirty: bool = False
    cls_lap: Optional[int] = None
    cls_type: Optional[str] = None
    cls_t: float = -math.inf
    slow_n: int = 0
    slow_first: float = 0.0
    slow_last: float = 0.0


def _wrap50(d: float) -> float:
    return ((d + 50.0) % 100.0) - 50.0


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class TelemetryLapProcessor(Processor):
    def __init__(self, bus: SessionMessageBus, session_type: str, session_path: Path):
        super().__init__(bus, session_type)
        self._session_path = Path(session_path)
        self._event_dir = self._session_path.parent
        self._start: Optional[datetime] = None
        self._now = 0.0
        self._next_due = math.inf
        self._cars: dict[str, _Car] = {}
        self._active = False
        self._calibration: Optional[dict] = None
        self._centreline: Optional[Centreline] = None
        self._map_retry_at: Optional[datetime] = None
        self._length_m: Optional[float] = None
        self._table: Any = None
        self._table_loaded = False
        self._counts = [0, 0, 0]
        self._count_conflicts = 0
        self._lap_clock: Optional[datetime] = None
        self._race_start: Optional[float] = None
        self._track_t: list = []
        self._track_v: list = []

    def subscribe(self) -> None:
        self._bus.on("livePosition:*", self._msg_position, priority=1)
        self._bus.on("liveTelemetry:*", self._msg_telemetry, priority=1)
        self._bus.on("positionStatus:*", self._msg_position_status, priority=1)
        self._bus.on("driverStatus:*", self._msg_driver_status, priority=1)
        self._bus.on("driverLaps:*", self._msg_laps, priority=1)
        self._bus.on("driverSegments:*", self._msg_segments, priority=1)
        self._bus.on("trackStatus", self._msg_track_status, priority=1)
        self._bus.on("sessionStatus", self._msg_session_status, priority=1)
        self._bus.on("trackCalibration", self._msg_calibration, priority=1)
        if self._session_type in PQ_TYPES:
            self._bus.on("driverLapClassification:*", self._msg_classification, priority=1)
        self._bus.on_clock(self._on_clock)

    def _car(self, num: str) -> _Car:
        car = self._cars.get(num)
        if car is None:
            car = self._cars[num] = _Car(num=num)
        return car

    def _arm(self, car: _Car, when: float) -> None:
        if when < car.due:
            car.due = when
        if when < self._next_due:
            self._next_due = when

    def _total(self) -> int:
        return sum(self._counts) if all(self._counts) else 0

    def _touch(self, clock_time: datetime) -> float:
        if self._start is None:
            self._start = self._bus.session_start or clock_time
        now = (clock_time - self._start).total_seconds()
        if now > self._now:
            self._now = now
        self._lap_clock = clock_time
        return now

    def _settle(self, clock_time: datetime) -> None:
        if self._now >= self._next_due:
            self._advance(self._now, clock_time)

    def _on_clock(self, clock_time: datetime) -> None:
        if self._map_retry_at is not None and clock_time >= self._map_retry_at:
            self._load_map(clock_time)
        self._touch(clock_time)
        self._settle(clock_time)

    def _msg_position(self, num: str, data: Any, clock_time: datetime) -> None:
        self._touch(clock_time)
        self._on_position(num, data)
        self._settle(clock_time)

    def _msg_telemetry(self, num: str, data: Any, clock_time: datetime) -> None:
        self._touch(clock_time)
        self._on_telemetry(num, data)
        self._settle(clock_time)

    def _msg_position_status(self, num: str, data: Any, clock_time: datetime) -> None:
        self._touch(clock_time)
        self._on_position_status(num, data)
        self._settle(clock_time)

    def _msg_driver_status(self, num: str, data: Any, clock_time: datetime) -> None:
        now = self._touch(clock_time)
        self._on_driver_status(num, data, now)
        self._settle(clock_time)

    def _msg_laps(self, num: str, data: Any, clock_time: datetime) -> None:
        now = self._touch(clock_time)
        self._on_laps(num, data, now)
        self._settle(clock_time)

    def _msg_segments(self, num: str, data: Any, clock_time: datetime) -> None:
        now = self._touch(clock_time)
        self._on_segments(num, data, now)
        self._settle(clock_time)

    def _msg_track_status(self, data: Any, clock_time: datetime) -> None:
        self._touch(clock_time)
        self._on_track_status(data)
        self._settle(clock_time)

    def _msg_classification(self, num: str, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict) or not valid_car(num):
            return
        lap, kind = data.get("lap"), data.get("type")
        if not isinstance(lap, int) or isinstance(lap, bool):
            return
        car = self._car(num)
        if car.cls_lap is not None and lap < car.cls_lap:
            return
        if lap != car.cls_lap:
            car.cls_t = self._touch(clock_time)
            car.slow_n = 0
        car.cls_lap, car.cls_type = lap, kind

    def _msg_calibration(self, data: Any, clock_time: datetime) -> None:
        self._touch(clock_time)
        self._on_calibration(data, clock_time)
        self._settle(clock_time)

    def _msg_session_status(self, data: Any, clock_time: datetime) -> None:
        now = self._touch(clock_time)
        if isinstance(data, dict) and data.get("Status") == "Finalised":
            self._active = False
        elif (isinstance(data, dict) and data.get("Status") == "Started"
              and self._session_type in RACE_TYPES and self._race_start is None):
            self._race_start = now
            for car in self._cars.values():
                car.dirty = True
                self._arm(car, now)
        self._settle(clock_time)

    def _on_track_status(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        status = data.get("status")
        self._track_t.append(self._now)
        self._track_v.append(status)
        if status not in ("inactive", "finished"):
            self._active = True

    def _under_red(self, t: float) -> bool:
        i = bisect.bisect_right(self._track_t, t) - 1
        return i >= 0 and self._track_v[i] == "red"

    def _on_calibration(self, data: Any, clock_time: datetime) -> None:
        try:
            self._calibration = {k: float(data[k]) for k in ("rotation_deg", "scale", "tx", "ty")}
        except (KeyError, TypeError, ValueError):
            self._calibration = None
            return
        if self._centreline is None:
            self._load_map(clock_time)

    def _load_map(self, clock_time: datetime) -> None:
        self._map_retry_at = None
        points = load_centreline_points_m(self._event_dir)
        if points is None:
            self._map_retry_at = clock_time + MAP_RETRY
            return
        try:
            self._length_m = float(NormalProjector(points).length)
        except (ValueError, RuntimeError):
            logger.error("TelemetryLapProcessor: projector unavailable", exc_info=True)
            return
        self._centreline = Centreline(points)
        logger.info("TelemetryLapProcessor: centreline loaded for %s", self._event_dir)

    def _reverse(self, dp: float) -> tuple:
        cl, cal = self._centreline, self._calibration
        if cl is None or cal is None or cl.length <= 0:
            return None, None
        station = (dp / 100.0 * cl.length) % cl.length
        n = cl.n
        i = max(0, min(int(np.searchsorted(cl.station, station, side="right")) - 1, n - 1))
        seglen = cl.seg_len[i]
        frac = (station - cl.station[i]) / seglen if seglen > 0 else 0.0
        cal_xy = cl.pts[i] + frac * (cl.pts[(i + 1) % n] - cl.pts[i])
        theta = math.radians(cal["rotation_deg"])
        c, s = math.cos(theta), math.sin(theta)
        t = np.array([cal["tx"], cal["ty"]], dtype=float)
        live_m = ((cal_xy - t) / cal["scale"]) @ np.array([[c, -s], [s, c]])
        return float(live_m[0] * 10.0), float(live_m[1] * 10.0)

    def _load_table(self) -> None:
        if self._table_loaded:
            return
        self._table_loaded = True
        if not analysis.runs_here():
            return
        try:
            from app.analysis import position_timing
            self._table = position_timing.pool_for(self._session_path).table()
        except Exception:
            logger.exception("Position timing table unavailable for %s", self._session_path)
            self._table = None

    def _on_driver_status(self, num: str, data: Any, now: float) -> None:
        if not isinstance(data, str) or not valid_car(num):
            return
        car = self._car(num)
        prev = car.status_v[-1] if car.status_v else None
        car.status_t.append(now)
        car.status_v.append(data)
        if data == "PIT" and prev is not None and prev != "PIT":
            car.bounds.append(_Boundary(now, "pit"))
            car.bounds.sort(key=lambda b: b.t)
            self._arm(car, now + PIT_MERGE_S + SIGHT_POST_S)
        elif prev == "PIT" and data != "PIT":
            car.bounds.append(_Boundary(now, "exit", CONFIRMED))
            car.bounds.sort(key=lambda b: b.t)
            car.dirty = True
            self._arm(car, now)

    def _status_at(self, car: _Car, t: float) -> str:
        i = bisect.bisect_right(car.status_t, t) - 1
        return car.status_v[i] if i >= 0 else "TRACK"

    def _on_position_status(self, num: str, data: Any) -> None:
        if not isinstance(data, dict) or not valid_car(num):
            return
        car = self._car(num)
        if data.get("state") == "OUTAGE" and _number(data.get("sinceMs")):
            car.outages.append([data["sinceMs"] / 1000.0, None])
        elif data.get("state") == "RESUMED" and _number(data.get("offsetMs")):
            if car.outages and car.outages[-1][1] is None:
                car.outages[-1][1] = data["offsetMs"] / 1000.0

    def _on_telemetry(self, num: str, row: Any) -> None:
        if not isinstance(row, dict) or not row.get("valid") or not valid_car(num):
            return
        if not _number(row.get("offsetMs")) or not _number(row.get("speed")):
            return
        car = self._car(num)
        t = row["offsetMs"] / 1000.0
        tel = SpeedSample(t, row["speed"], row.get("rpm"), row.get("gear"),
                          row.get("throttle"), row.get("brake"))
        if car.last_tel_t is not None and t - car.last_tel_t > TEL_OUTAGE_S:
            car.outages.append([car.last_tel_t, t])
            car.dirty = True
            self._arm(car, t)
        if car.last_tel_t is None or t > car.last_tel_t:
            car.last_tel_t = t
        i = bisect.bisect_right(car.tel_t, t)
        car.tel_t.insert(i, t)
        car.tel.insert(i, tel)
        if len(car.tel_t) > TEL_CAP:
            cut = len(car.tel_t) - TEL_KEEP
            del car.tel_t[:cut], car.tel[:cut]
        car.pending.append(_Sample(t, tel, row.get("rpm"), row.get("gear")))
        self._arm(car, t + POS_GAP_S)

    def _on_position(self, num: str, row: Any) -> None:
        if not isinstance(row, dict) or not valid_car(num):
            return
        dp, off = row.get("dp"), row.get("offsetMs")
        if not _number(off):
            return
        if not _number(dp):
            if _number(row.get("mdp")) or row.get("far"):
                self._note_off_band(self._car(num), off / 1000.0)
            return
        car = self._car(num)
        t = off / 1000.0
        held = car.held
        if held is not None:
            if t <= held.t:
                return
            held.dt_next = t - held.t
            self._release(car, held)
            fix = _Fix(t, float(dp), dt_prev=t - held.t)
        else:
            fix = _Fix(t, float(dp))
        car.held = fix
        self._arm(car, t + POS_GAP_S)
        self._flush(car, self._now)

    @staticmethod
    def _note_off_band(car: _Car, t: float) -> None:
        if car.off_t and t <= car.off_t[-1]:
            return
        car.off_t.append(t)
        if len(car.off_t) > FIX_CAP:
            del car.off_t[:len(car.off_t) - FIX_KEEP]

    @staticmethod
    def _off_band_after(car: _Car, i: int) -> bool:
        j = bisect.bisect_right(car.off_t, car.fix_t[i - 1])
        return j < len(car.off_t) and (i >= len(car.fix_t) or car.off_t[j] < car.fix_t[i])

    def _reckon(self, car: _Car, t0: float, t1: float) -> float:
        done, metres = t0, 0.0
        if car.reckoned is not None and car.reckoned[0] == t0 and car.reckoned[1] <= t1:
            _, done, metres = car.reckoned
        lo = max(bisect.bisect_right(car.tel_t, done) - 1, 0)
        hi = bisect.bisect_right(car.tel_t, t1) + 1
        metres += travelled(car.tel[lo:hi], done, t1)
        car.reckoned = (t0, t1, metres)
        return metres

    def _correction(self, fix: _Fix) -> float:
        self._load_table()
        if self._table is None:
            return 0.0
        return self._table.correction_ms(fix.dt_prev, fix.dt_next) / 1000.0

    def _release(self, car: _Car, fix: _Fix) -> None:
        if car.held is fix:
            car.held = None
        t = max(fix.t + self._correction(fix), car.last_rel_t + 0.001)
        prev_t = car.fix_t[-1] if car.fix_t else None
        prev_u = car.u
        if prev_u is None:
            u = fix.dp
        else:
            u = prev_u + _wrap50(fix.dp - (prev_u % 100.0))
        car.u = u
        car.last_rel_t = t
        if prev_t is not None and prev_u is not None and math.floor(u / 100.0) > math.floor(prev_u / 100.0):
            level = 100.0 * math.floor(u / 100.0)
            self._add_candidate(car, *self._cross_time(car, prev_t, prev_u, t, u, level))
        car.fix_t.append(t)
        car.fix_u.append(u)
        if len(car.fix_t) > FIX_CAP:
            cut = len(car.fix_t) - FIX_KEEP
            del car.fix_t[:cut], car.fix_u[:cut]

    def _cross_time(self, car: _Car, t0: float, u0: float, t1: float, u1: float, level: float) -> tuple:
        linear = t0 + (t1 - t0) * (level - u0) / (u1 - u0) if u1 > u0 else t1
        if t1 - t0 <= POS_GAP_S or t1 - t0 > MAX_INTERVAL_S or not self._length_m:
            return linear, "position"
        i0 = bisect.bisect_right(car.tel_t, t0)
        i1 = bisect.bisect_left(car.tel_t, t1)
        prev_t, prev_u = t0, u0
        for ts in car.tel_t[i0:i1]:
            lo = bisect.bisect_left(car.tel_t, t0 - 1.0)
            hi = bisect.bisect_right(car.tel_t, ts + 2.0)
            result = integrate(car.tel[lo:hi], t0, ts)
            if not result.fresh:
                return linear, "position"
            us = u0 + result.distance_m / self._length_m * 100.0
            if us >= level:
                span = us - prev_u
                return (prev_t + (ts - prev_t) * (level - prev_u) / span if span > 0 else ts), "integrated"
            prev_t, prev_u = ts, us
        return linear, "position"

    def _add_candidate(self, car: _Car, t: float, source: str) -> None:
        for b in car.bounds:
            if b.source in SEAM_SOURCES and abs(b.t - t) < DEDUP_S:
                return
        absorbed = any(b.source == "timing" and abs(b.t - t) <= MISSED_PRE_S for b in car.bounds)
        car.bounds.append(_Boundary(t, source, ABSORBED if absorbed else PENDING))
        car.bounds.sort(key=lambda b: b.t)
        car.dirty = True
        self._arm(car, t + SIGHT_POST_S)

    def _flush(self, car: _Car, now: float) -> None:
        while car.pending:
            s = car.pending[0]
            i = bisect.bisect_right(car.fix_t, s.t)
            if i >= len(car.fix_t):
                if now < s.t + POS_GAP_S:
                    break
                if car.held is not None:
                    self._release(car, car.held)
                    continue
            if i == 0:
                car.pending.popleft()
                continue
            car.pending.popleft()
            f0_t, f0_u = car.fix_t[i - 1], car.fix_u[i - 1]
            if self._off_band_after(car, i) and self._length_m:
                u = f0_u + self._reckon(car, f0_t, s.t) / self._length_m * 100.0
                self._place(car, s, u, False, f0_t, True)
            elif i < len(car.fix_t) and car.fix_t[i] - f0_t <= POS_GAP_S:
                f1_t, f1_u = car.fix_t[i], car.fix_u[i]
                frac = (s.t - f0_t) / (f1_t - f0_t) if f1_t > f0_t else 0.0
                self._place(car, s, f0_u + frac * (f1_u - f0_u), False, f0_t)
            elif s.t - f0_t <= MAX_INTERVAL_S and self._length_m:
                lo = bisect.bisect_left(car.tel_t, f0_t - 1.0)
                hi = bisect.bisect_right(car.tel_t, s.t + 2.0)
                result = integrate(car.tel[lo:hi], f0_t, s.t)
                if result.fresh:
                    self._place(car, s, f0_u + result.distance_m / self._length_m * 100.0, True, f0_t)

    def _place(self, car: _Car, s: _Sample, u: float, fallback: bool, pos_t: float,
               off_band: bool = False) -> None:
        if not self._active:
            return
        if fallback and not self._hint_agrees(car, u, s.t):
            return
        status = self._status_at(car, s.t)
        car.placed.append(_Placed(s.t, u, fallback, s.tel, s.rpm, s.gear,
                                  int(round(pos_t * 1000)), status in ELIGIBLE, off_band))
        car.placed_t.append(s.t)
        if self._session_type in PQ_TYPES:
            self._check_slow(car, s.t, u % 100.0, s.tel.speed_kmh, status)

    def _reference(self, car: _Car) -> Optional[tuple]:
        if car.ref_dirty:
            best = None
            for number, (dur, curve) in car.lap_ref.items():
                key = (dur, number)
                if best is None or key < best[0]:
                    best = (key, curve)
            car.ref = None if best is None else best[1]
            car.ref_dirty = False
        return car.ref

    def _note_lap(self, car: _Car, number: int, rows: list) -> None:
        if (rows and rows[0][3] == 0.0 and rows[-1][3] == 100.0 and rows[-1][0] > rows[0][0]
                and all(r[4] is not None for r in rows)):
            xs = [-1e9] + [r[3] for r in rows] + [1e9]
            ys = [rows[0][4]] + [r[4] for r in rows] + [rows[-1][4]]
            car.lap_ref[number] = (rows[-1][0] - rows[0][0], (xs, ys))
        elif number in car.lap_ref:
            del car.lap_ref[number]
        else:
            return
        car.ref_dirty = True

    def _check_slow(self, car: _Car, t: float, dp: float, speed: Any, status: str) -> None:
        if (status not in ELIGIBLE or car.cls_type != "PUSH" or car.cls_lap is None
                or t < car.cls_t or not _number(speed)):
            car.slow_n = 0
            return
        curve = self._reference(car)
        if curve is None:
            car.slow_n = 0
            return
        xs, ys = curve
        i = bisect.bisect_right(xs, dp)
        x0, y0 = xs[i - 1], ys[i - 1]
        ref = y0 + (ys[i] - y0) * (dp - x0) / (xs[i] - x0)
        if speed > ref * (1 - SLOW_FRACTION):
            car.slow_n = 0
            return
        ms = t * 1000.0
        if car.slow_n and ms >= car.slow_last:
            car.slow_n += 1
        else:
            car.slow_n = 1
            car.slow_first = ms
        car.slow_last = ms
        if car.slow_n >= SLOW_MIN_SAMPLES and ms - car.slow_first >= SLOW_MIN_SPAN_MS:
            car.slow_n = 0
            self._bus.emit(f"slowLap:{car.num}:{car.cls_lap}", {"trackPct": dp}, self._lap_clock)

    def _hint_agrees(self, car: _Car, u: float, t: float) -> bool:
        n = self._total()
        if n == 0 or not car.hints:
            return True
        i = bisect.bisect_right([h[0] for h in car.hints[-50:]], t) - 1
        if i < 0:
            return True
        hint = car.hints[-50:][i][1]
        m = int(((u % 100.0) / 100.0) * n) % n
        d = abs(hint - m)
        return min(d, n - d) <= HINT_TOLERANCE

    def _on_laps(self, num: str, data: Any, now: float) -> None:
        if not isinstance(data, dict) or not valid_car(num):
            return
        laps = data.get("currentLap")
        if isinstance(laps, int) and not isinstance(laps, bool):
            car = self._car(num)
            if car.laps_seen is not None and laps > car.laps_seen:
                self._wrap(car, now)
            car.laps_seen = laps

    def _on_segments(self, num: str, data: Any, now: float) -> None:
        if not isinstance(data, dict) or not valid_car(num):
            return
        counts = data.get("counts")
        if isinstance(counts, dict):
            for si, count in counts.items():
                if not 0 <= si < 3:
                    continue
                if not self._counts[si]:
                    self._counts[si] = count
                elif count != self._counts[si]:
                    self._count_conflicts += 1
        updates: list = []
        for si, j, on in data.get("updates") or ():
            if not 0 <= j < self._counts[si]:
                if self._counts[si]:
                    self._count_conflicts += 1
                continue
            updates.append((si, j, on))
        n = self._total()
        if updates and n:
            self._hint(self._car(num), now, updates, n)

    def _wrap(self, car: _Car, now: float) -> None:
        if car.wraps and now - car.wraps[-1][0] < WRAP_DEDUP_S:
            return
        car.wraps.append([now, False])
        self._arm(car, now + MISSED_POST_S)

    def _hint(self, car: _Car, now: float, updates: list, n: int) -> None:
        clears = 0
        held = len(car.painted)
        for si, j, on in updates:
            g = sum(self._counts[:si]) + j
            if on:
                car.painted.add(g)
                car.lit_t.append(now)
                car.lit_g.append(g)
            else:
                car.painted.discard(g)
                clears += 1
        if clears and clears >= held:
            car.painted = {sum(self._counts[:si]) + j for si, j, on in updates if on}
        if car.painted:
            car.hints.append((now, max(car.painted)))
            if max(car.painted) <= HINT_TOLERANCE:
                self._arm(car, now)
            if len(car.hints) > 400:
                del car.hints[:200]

    def _sighted(self, car: _Car, lo: float, hi: float) -> bool:
        n = self._total()
        if n == 0:
            return True
        near = [h for h in car.hints if lo - ALIVE_S <= h[0] <= hi + ALIVE_S]
        wraps = [w for w in car.wraps if lo <= w[0] <= hi]
        if not near and not wraps:
            return True
        accept = set(range(HINT_TOLERANCE + 1))
        return bool(wraps) or any(lo <= t <= hi and idx in accept for t, idx in near)

    def _advance(self, now: float, clock_time: datetime) -> None:
        self._next_due = math.inf
        for car in self._cars.values():
            if car.due <= now:
                car.due = math.inf
                if car.held is not None and now >= car.held.t + POS_GAP_S:
                    self._release(car, car.held)
                self._flush(car, now)
                self._resolve(car, now)
                if car.dirty:
                    car.dirty = False
                    self._commit(car, clock_time)
                self._rearm(car, now)
            if car.due < self._next_due:
                self._next_due = car.due

    def _rearm(self, car: _Car, now: float) -> None:
        due = math.inf
        if car.held is not None:
            due = min(due, car.held.t + POS_GAP_S)
        if car.pending:
            due = min(due, car.pending[0].t + POS_GAP_S)
        for b in car.bounds:
            if b.state == PENDING:
                span = SIGHT_POST_S + (PIT_MERGE_S if b.source == "pit" else 0.0)
                due = min(due, b.t + span)
        for w in car.wraps:
            if not w[1]:
                due = min(due, w[0] + MISSED_POST_S)
        car.due = max(due, now + 0.001) if due < math.inf else math.inf

    def _resolve(self, car: _Car, now: float) -> None:
        for b in list(car.bounds):
            if b.state != PENDING:
                continue
            if b.source == "pit":
                if now < b.t + PIT_MERGE_S + SIGHT_POST_S:
                    continue
                b.state = CONFIRMED
                car.dirty = True
            elif now >= b.t + SIGHT_POST_S or self._opened(car, b.t, now):
                ok = self._sighted(car, b.t - SIGHT_PRE_S, b.t + SIGHT_POST_S)
                if ok and b.source in CROSSING_SOURCES:
                    claimed = self._claim_wrap(car, b.t)
                    ok = claimed or self._flagged(car, b.t) or self._enough_lit(car, b)
                b.state = CONFIRMED if ok else PHANTOM
                car.dirty = True
        for w in car.wraps:
            if w[1] or now < w[0] + MISSED_POST_S:
                continue
            w[1] = True
            tw = w[0]
            covered = (
                any(b.source in ("position", "integrated") and b.state != PHANTOM
                    and tw - MISSED_PRE_S <= b.t <= tw + MISSED_POST_S for b in car.bounds)
                or any(b.source == "timing" and abs(b.t - tw) <= MISSED_PRE_S for b in car.bounds)
                or any(b.source == "pit" and b.state != ABSORBED and abs(b.t - tw) <= 2 * PIT_MERGE_S
                       for b in car.bounds)
                or self._status_at(car, tw) not in ELIGIBLE
            )
            if not covered:
                car.bounds.append(_Boundary(tw, "timing", CONFIRMED))
                car.bounds.sort(key=lambda b: b.t)
                car.dirty = True

    def _opened(self, car: _Car, t: float, now: float) -> bool:
        if not any(len(w) < 3 and t - DEDUP_S <= w[0] <= now for w in car.wraps):
            return False
        accept = range(HINT_TOLERANCE + 1)
        return any(t - SIGHT_PRE_S <= h[0] <= now and h[1] in accept for h in car.hints)

    def _claim_wrap(self, car: _Car, t: float) -> bool:
        for w in car.wraps:
            if len(w) < 3 and t - DEDUP_S <= w[0] <= t + SIGHT_POST_S:
                w.append(True)
                return True
        return False

    def _flagged(self, car: _Car, t: float) -> bool:
        for st, sv in zip(car.status_t, car.status_v):
            if sv == "CHECKERED":
                return st <= t + DEDUP_S
        return False

    def _enough_lit(self, car: _Car, end: _Boundary) -> bool:
        if not self._total():
            return True
        rs = self._race_start
        prev = None
        for x in car.bounds:
            if x is end:
                break
            if (x.state == CONFIRMED or (x.source == "pit" and x.state == PENDING)) and (rs is None or x.t >= rs):
                prev = x
        if prev is None:
            lo = rs
        elif prev.source == "pit":
            return True
        else:
            lo = prev.t
        if lo is None:
            return True
        hi = end.t
        i = bisect.bisect_left(car.lit_t, lo - LIGHT_PRE_S)
        j = bisect.bisect_right(car.lit_t, hi + LIGHT_POST_S)
        return len(set(car.lit_g[i:j])) >= (self._total() + 1) // 2

    def _laps(self, car: _Car) -> tuple:
        laps = []
        start: Optional[_Boundary] = None
        number = 1
        gap = bool(car.status_v) and car.status_v[0] == "PIT"
        bounds = car.bounds
        rs = self._race_start
        if self._session_type in RACE_TYPES:
            if rs is None:
                return laps, None
            gap = self._status_at(car, rs) == "PIT"
            start = None if gap else _Boundary(rs, "start", CONFIRMED)
            bounds = [b for b in car.bounds if b.t >= rs]
        for b in bounds:
            if b.state == PENDING:
                break
            if b.state != CONFIRMED:
                continue
            if b.source == "exit":
                if gap:
                    gap, start = False, b
            elif gap:
                continue
            elif b.source == "pit":
                if start is not None and start.source in SEAM_SOURCES and b.t - start.t <= PIT_MERGE_S:
                    start = None
                else:
                    laps.append((number, start, b))
                    number += 1
                    start = None
                gap = True
            else:
                laps.append((number, start, b))
                number += 1
                if self._under_red(b.t):
                    start, gap = None, True
                else:
                    start = b
        return laps, ((number, start) if start is not None else None)

    def _commit(self, car: _Car, clock_time: datetime) -> None:
        laps, opened = self._laps(car)
        for number, start, end in laps:
            a = start.t if start is not None else -math.inf
            sig = (a, end.t, start.source if start is not None else "", end.source,
                   self._incomplete(car, a, end.t),
                   bisect.bisect_left(car.placed_t, a), bisect.bisect_left(car.placed_t, end.t))
            if car.signatures.get(number) == sig:
                continue
            car.signatures[number] = sig
            rows = self._rows(car, start, end)
            key = hash(str(rows))
            if car.emitted.get(number) != key:
                car.emitted[number] = key
                self._note_lap(car, number, rows)
                self._bus.emit(f"telemetryLap:{car.num}:{number}", rows, clock_time)
        if opened is not None:
            key = (opened[0], opened[1].t, opened[1].source)
            if car.started != key:
                car.started = key
                self._bus.emit(f"telemetryLapStart:{car.num}", {
                    "lap": key[0], "t_ms": int(round(key[1] * 1000)), "source": key[2]}, clock_time)
        elif car.started is not None:
            car.started = None
        last = len(laps)
        for number in [n for n in car.emitted if n > last]:
            del car.emitted[number]
            car.signatures.pop(number, None)
            self._note_lap(car, number, [])
            self._bus.emit(f"telemetryLap:{car.num}:{number}", [], clock_time)

    def _incomplete(self, car: _Car, a: float, b: float) -> int:
        return int(any(o[0] < b and (o[1] is None or o[1] > a) for o in car.outages))

    def _rows(self, car: _Car, start: Optional[_Boundary], end: _Boundary) -> list:
        a = start.t if start is not None else -math.inf
        b = end.t
        lo = bisect.bisect_left(car.placed_t, a) if start is not None else 0
        hi = bisect.bisect_left(car.placed_t, b)
        flag = self._incomplete(car, a if start is not None else -math.inf, b)
        start_seam = start is not None and start.source in SEAM_SOURCES
        end_seam = end.source in SEAM_SOURCES
        kept = []
        last_dp = -math.inf
        holding = False
        for p in car.placed[lo:hi]:
            if not p.eligible:
                continue
            dp = p.u % 100.0
            if start is not None and start_seam and p.t - a < EDGE_SKIP_S and dp > 50.0:
                continue
            if end_seam and b - p.t < EDGE_SKIP_S and dp < 50.0:
                continue
            if end.source == "timing" and b - p.t <= MISSED_SKIP_S:
                continue
            holding = holding or p.off_band
            if dp < last_dp:
                if not (holding and last_dp - dp < 50.0):
                    continue
                dp = last_dp
            elif not p.off_band:
                holding = False
            last_dp = dp
            kept.append((p, dp))
        if start is not None and b > a:
            edges = [a] + [p.t for p, _ in kept] + [b]
            lost = sum(g for g in (y - x for x, y in zip(edges, edges[1:])) if g > POS_GAP_S)
            if 1.0 - lost / (b - a) < MIN_COVERAGE:
                return []
        rows = []
        sf_x, sf_y = self._reverse(0.0)
        if start_seam and kept:
            p = kept[0][0]
            rows.append([int(round(a * 1000)), sf_x, sf_y, 0.0, p.tel.speed_kmh, p.rpm, p.gear,
                         p.tel.throttle, p.tel.brake, p.pos_ms, flag])
        for p, dp in kept:
            dp = round(dp, 3)
            x, y = self._reverse(dp)
            rows.append([int(round(p.t * 1000)), x, y, dp, p.tel.speed_kmh, p.rpm, p.gear,
                         p.tel.throttle, p.tel.brake, p.pos_ms, flag])
        if end_seam and kept:
            p = kept[-1][0]
            rows.append([int(round(b * 1000)), sf_x, sf_y, 100.0, p.tel.speed_kmh, p.rpm, p.gear,
                         p.tel.throttle, p.tel.brake, p.pos_ms, flag])
        return rows
