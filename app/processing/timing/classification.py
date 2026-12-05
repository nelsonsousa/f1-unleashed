"""Classification."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus


@dataclass
class DriverCls:
    cur_lap: Optional[int] = None
    status: Optional[str] = None
    types: dict = field(default_factory=dict)


class LapClassification:

    def __init__(self, bus: SessionMessageBus, session_type: str, no_new_lap=None):
        self._bus = bus
        self._session_type = session_type
        self._is_race = session_type == "race"
        self._no_new_lap = no_new_lap
        self._drivers: dict[str, DriverCls] = {}

    def _drv(self, num: str) -> DriverCls:
        d = self._drivers.get(num)
        if d is None:
            d = DriverCls()
            self._drivers[num] = d
        return d

    def _set(self, num: str, d: DriverCls, t: str, clock_time: datetime,
             track_pct: Optional[float] = None) -> None:
        if d.cur_lap is None:
            return
        known = d.types.get(d.cur_lap)
        if known == t or known == "PIT" or (t == "OUT" and known is not None):
            return
        d.types[d.cur_lap] = t
        self._bus.emit(f"driverLapClassification:{num}",
                       {"lap": d.cur_lap, "trackPct": track_pct, "type": t}, clock_time)

    def on_status(self, num: str, status: Any, clock_time: datetime) -> None:
        if not isinstance(status, str):
            return
        d = self._drv(num)
        prev, d.status = d.status, status
        if status != prev and status in ("OUT", "PIT"):
            self._set(num, d, status, clock_time)

    def on_laps(self, num: str, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        d = self._drv(num)
        cur = data.get("currentLap")
        if not isinstance(cur, int) or cur == d.cur_lap:
            return
        d.cur_lap = cur
        if self._no_new_lap is not None and self._no_new_lap(num):
            return
        if d.status == "TRACK":
            self._set(num, d, "PUSH", clock_time, 0.0)
        elif d.status == "OUT":
            self._set(num, d, "OUT", clock_time)

    def on_slow(self, num: str, lap: Any, data: Any, clock_time: datetime) -> None:
        d = self._drv(num)
        try:
            lap = int(lap)
        except (TypeError, ValueError):
            return
        if lap != d.cur_lap or d.types.get(lap) != "PUSH":
            return
        pct = data.get("trackPct") if isinstance(data, dict) else None
        self._set(num, d, "SLOW", clock_time, pct)
