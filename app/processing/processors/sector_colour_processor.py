"""Sector colour processor."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor

WHITE_STATUS = {"OUT", "PIT", "STOP"}


def _parse_sector_ms(v: Any) -> Optional[int]:
    if not isinstance(v, str) or not v.strip():
        return None
    try:
        return round(float(v) * 1000)
    except ValueError:
        return None


class SectorColourProcessor(Processor):
    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._is_race = session_type == "race"
        self._sectors: dict[str, list] = {}
        self._lap: dict[str, int] = {}
        self._display_lap: dict[str, int] = {}
        self._status: dict[str, Optional[str]] = {}
        self._best_sec: list = [None, None, None]
        self._fastest_sec: dict[int, list] = {}
        self._part: Optional[int] = None
        self._emitted: dict[str, tuple] = {}

    def subscribe(self) -> None:
        self._bus.on("driverSectors:*", self._on_sectors, priority=1)
        self._bus.on("driverLaps:*", self._on_laps, priority=1)
        self._bus.on("driverSectorLap:*", self._on_sector_lap, priority=1)
        self._bus.on("driverStatus:*", self._on_status, priority=1)
        self._bus.on("qualifyingPart", self._on_part, priority=1)

    def _on_sector_lap(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, int):
            self._display_lap[num] = data

    def _on_laps(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and data.get("currentLap") is not None:
            self._lap[num] = data["currentLap"]

    def _seclap(self, num: str):
        """Seclap."""
        return self._display_lap.get(num, self._lap.get(num))

    def _on_status(self, num: str, data: Any, clock_time: datetime) -> None:
        st = data if isinstance(data, str) else None
        if st != self._status.get(num):
            self._status[num] = st
            self._emit(num, clock_time)

    def _on_part(self, data: Any, clock_time: datetime) -> None:
        part = data if isinstance(data, int) else None
        if part == self._part:
            return
        self._part = part
        self._best_sec = [None, None, None]
        for num in list(self._sectors):
            self._emit(num, clock_time)

    def _on_sectors(self, num: str, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, list):
            return
        vals = [None, None, None]
        for i in range(min(3, len(data))):
            s = data[i]
            vals[i] = _parse_sector_ms(s.get("value") if isinstance(s, dict) else None)
        self._sectors[num] = vals
        recompute_all = False
        if self._is_race:
            lap = self._seclap(num)
            if lap is not None:
                fs = self._fastest_sec.setdefault(lap, [None, None, None])
                for i in range(3):
                    if vals[i] is not None and (fs[i] is None or vals[i] < fs[i]):
                        fs[i] = vals[i]
                        recompute_all = True
        else:
            for i in range(3):
                if vals[i] is not None and (self._best_sec[i] is None or vals[i] < self._best_sec[i]):
                    self._best_sec[i] = vals[i]
                    recompute_all = True
        if recompute_all:
            for n in list(self._sectors):
                self._emit(n, clock_time)
        else:
            self._emit(num, clock_time)

    def _band(self, delta_ms: int) -> str:
        if delta_ms <= 0:
            return "purple"
        s = delta_ms / 1000.0
        if s < 0.1:
            return "blue"
        if s < 0.2:
            return "green"
        if s < 0.5:
            return "yellow"
        if s < 1.0:
            return "orange"
        return "red"

    def _colours_for(self, num: str) -> list:
        vals = self._sectors.get(num)
        if not vals:
            return [None, None, None]
        if not self._is_race and self._status.get(num) in WHITE_STATUS:
            return ["white" if v is not None else None for v in vals]
        out = [None, None, None]
        for i in range(3):
            v = vals[i]
            if v is None:
                continue
            if self._is_race:
                lap = self._seclap(num)
                ref = self._fastest_sec.get(lap, [None, None, None])[i] if lap is not None else None
            else:
                ref = self._best_sec[i]
            out[i] = "purple" if ref is None else self._band(v - ref)
        return out

    def _emit(self, num: str, clock_time: datetime) -> None:
        colours = self._colours_for(num)
        key = tuple(colours)
        if self._emitted.get(num) == key:
            return
        self._emitted[num] = key
        self._bus.emit(f"driverSectorColour:{num}", colours, clock_time)
