from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.nearest_projection import NearestProjector
from app.processing.processors.base import Processor
from app.processing.processors.live_telemetry_processor import valid_car
from app.services.track_calibration import (
    DEFAULT_BAND_M,
    load_band_m,
    load_centreline_points_m,
)

logger = logging.getLogger(__name__)

OUTAGE_MS = 5000
MAP_RETRY = timedelta(seconds=5)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class _Car:
    def __init__(self):
        self.last_good_ms: Optional[int] = None
        self.outage = False
        self.prev_station: Optional[float] = None
        self.t_prev: Optional[float] = None


class LivePositionProcessor(Processor):
    def __init__(self, bus: SessionMessageBus, session_type: str, event_dir: Path):
        super().__init__(bus, session_type)
        self._event_dir = Path(event_dir)
        self._projector: Optional[NearestProjector] = None
        self._map_retry_at: Optional[datetime] = None
        self._band_m = DEFAULT_BAND_M
        self._calibration: Optional[tuple] = None
        self._start: Optional[datetime] = None
        self._now = 0
        self._deadline: Optional[int] = None
        self._cars: dict[str, _Car] = {}

    def subscribe(self) -> None:
        self._bus.on("trackCalibration", self._on_calibration)
        self._bus.on("Position.z", self._on_position)
        self._bus.on_clock(self._on_clock)

    def _rel_ms(self, clock_time: datetime) -> int:
        if self._start is None:
            self._start = self._bus.session_start or clock_time
        return int((clock_time - self._start).total_seconds() * 1000)

    def _ready(self) -> bool:
        return self._projector is not None and self._calibration is not None

    def _car(self, num: str) -> _Car:
        car = self._cars.get(num)
        if car is None:
            car = self._cars[num] = _Car()
        return car

    def _on_calibration(self, data: Any, clock_time: datetime) -> None:
        try:
            theta = math.radians(data["rotation_deg"])
            self._calibration = (math.cos(theta), math.sin(theta), float(data["scale"]),
                                 float(data["tx"]), float(data["ty"]))
        except (KeyError, TypeError, ValueError):
            self._calibration = None
            return
        if self._projector is None:
            self._load_map(clock_time)

    def _load_map(self, clock_time: datetime) -> None:
        self._map_retry_at = None
        points = load_centreline_points_m(self._event_dir)
        if points is None:
            self._map_retry_at = clock_time + MAP_RETRY
            return
        self._band_m = load_band_m(self._event_dir)
        try:
            self._projector = NearestProjector(points)
        except (ValueError, RuntimeError):
            logger.error("LivePositionProcessor: projector unavailable", exc_info=True)
            return
        logger.info("LivePositionProcessor: centreline loaded for %s", self._event_dir)

    def _on_clock(self, clock_time: datetime) -> None:
        self._advance(self._rel_ms(clock_time), clock_time)

    def _advance(self, offset_ms: int, clock_time: datetime) -> None:
        if offset_ms <= self._now:
            return
        self._now = offset_ms
        if self._deadline is None or offset_ms < self._deadline:
            return
        self._deadline = None
        for num, car in self._cars.items():
            if car.last_good_ms is None or car.outage:
                continue
            due = car.last_good_ms + OUTAGE_MS
            if offset_ms >= due:
                car.outage = True
                self._bus.emit(f"positionStatus:{num}", {
                    "offsetMs": offset_ms, "state": "OUTAGE",
                    "sinceMs": car.last_good_ms, "lastGoodMs": car.last_good_ms,
                }, clock_time)
            elif self._deadline is None or due < self._deadline:
                self._deadline = due

    def _on_position(self, data: Any, clock_time: datetime) -> None:
        if self._map_retry_at is not None and clock_time >= self._map_retry_at:
            self._load_map(clock_time)
        if not self._ready() or not isinstance(data, dict):
            return
        offset_ms = self._rel_ms(clock_time)
        self._advance(offset_ms, clock_time)
        snapshots = data.get("Position")
        if not isinstance(snapshots, list):
            return
        batch: list[tuple[str, Any]] = []
        for snapshot in snapshots:
            entries = snapshot.get("Entries") if isinstance(snapshot, dict) else None
            if not isinstance(entries, dict):
                continue
            for num, pos in entries.items():
                if valid_car(num) and isinstance(pos, dict):
                    self._entry(num, pos, offset_ms, batch)
        if batch:
            self._bus.emit_batch(batch, clock_time)

    def _entry(self, num: str, pos: dict, offset_ms: int, batch: list) -> None:
        car = self._car(num)
        x, y = pos.get("X"), pos.get("Y")
        row = {"offsetMs": offset_ms, "x": None, "y": None, "dp": None, "mdp": None, "valid": False}
        if _number(x) and _number(y) and not (x == 0 and y == 0):
            late = car.last_good_ms is not None and offset_ms <= car.last_good_ms
            if not late:
                if car.outage:
                    batch.append((f"positionStatus:{num}", {
                        "offsetMs": offset_ms, "state": "RESUMED",
                        "outageMs": offset_ms - car.last_good_ms}))
                    car.outage = False
                car.last_good_ms = offset_ms
                if self._deadline is None or offset_ms + OUTAGE_MS < self._deadline:
                    self._deadline = offset_ms + OUTAGE_MS
            row.update(x=round(float(x), 1), y=round(float(y), 1), valid=True)
            if not late:
                row.update(self._project(car, x, y, offset_ms / 1000.0))
        row["lastGoodMs"] = car.last_good_ms
        row["freshnessMs"] = max(0, offset_ms - car.last_good_ms) if car.last_good_ms is not None else None
        batch.append((f"livePosition:{num}", row))

    def _project(self, car: _Car, x: float, y: float, t: float) -> dict:
        cos, sin, scale, tx, ty = self._calibration
        px, py = x / 10.0, y / 10.0
        cxy = (scale * (cos * px - sin * py) + tx, scale * (sin * px + cos * py) + ty)
        dt = t - car.t_prev if car.prev_station is not None and car.t_prev is not None else None
        fix = self._projector.locate(cxy, car.prev_station, dt)
        if fix is None or not (math.isfinite(fix.station) and math.isfinite(fix.offset)):
            return {"far": True}
        mdp = round(fix.station / self._projector.length * 100.0, 3)
        if abs(fix.offset) > self._band_m:
            return {"mdp": mdp}
        car.prev_station = fix.station
        car.t_prev = t
        return {"dp": mdp, "mdp": mdp}
