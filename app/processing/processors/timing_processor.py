"""Timing processor."""

from datetime import datetime
from typing import Any

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor
from app.processing.timing.classification import LapClassification
from app.processing.timing.gaps import DriverGaps
from app.processing.timing.laps import LapTiming
from app.processing.timing.sectors import SectorTiming
from app.processing.timing.standings import Standings
from app.processing.timing.status import DriverStatus

_ENDED_LAP = ("LastLapTime", "BestLapTime", "NumberOfLaps")
_NEW_LAP = ("Position", "KnockedOut")


def _view(lines: dict, keys: tuple) -> dict:
    return {"Lines": {num: ({k: d[k] for k in keys if k in d} if isinstance(d, dict) else d)
                      for num, d in lines.items()}}


class TimingProcessor(Processor):

    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._is_race = session_type == "race"
        self._is_qualifying = session_type == "qualifying"
        self._laps = LapTiming(bus, session_type)
        self._sectors = SectorTiming(bus, session_type)
        self._status = DriverStatus(bus, session_type)
        self._gaps = DriverGaps(bus, session_type)
        self._standings = Standings(bus, session_type)
        self._classification = LapClassification(bus, session_type, self._status.no_new_lap)

    def subscribe(self) -> None:
        bus = self._bus
        bus.on("TimingData", self._on_timing)
        bus.on("RaceControlMessages", self._status.on_rcm)
        bus.on("trackStatus", self._status.on_track_status)
        bus.on("sessionStatus", self._laps.on_session_status)
        bus.on("sessionStatus", self._sectors.on_session_status, priority=1)
        bus.on("qualifyingPart", self._on_qualifying_part)
        if self._is_race:
            bus.on("LapCount", self._laps.on_lap_count)
            bus.on("driverList", self._laps.on_driver_list)
        if self._is_qualifying:
            bus.on("SessionInfo", self._standings.on_session_info)
        bus.on("driverStatus:*", self._on_driver_status, priority=1)
        bus.on("driverLaps:*", self._on_driver_laps, priority=1)
        bus.on("driverLapClassification:*", self._sectors.on_classification, priority=1)
        bus.on("slowLap:*:*", self._classification.on_slow, priority=1)

    def _on_qualifying_part(self, data: Any, clock_time: datetime) -> None:
        if self._is_qualifying:
            self._status.on_qualifying_part(data, clock_time)
        self._laps.on_qualifying_part(data, clock_time)
        self._sectors.on_qualifying_part(data, clock_time)
        if self._is_qualifying:
            self._standings.on_qualifying_part(data, clock_time)

    def _on_driver_status(self, num: str, data: Any, clock_time: datetime) -> None:
        self._classification.on_status(num, data, clock_time)
        self._sectors.on_status(num, data, clock_time)

    def _on_driver_laps(self, num: str, data: Any, clock_time: datetime) -> None:
        self._classification.on_laps(num, data, clock_time)
        self._sectors.on_laps(num, data, clock_time)

    def _on_timing(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        lines = data.get("Lines")
        if not isinstance(lines, dict):
            self._gaps.on_timing(data, clock_time)
            return
        self._sectors.on_timing(_view(lines, ("Sectors",)), clock_time)
        self._laps.on_timing(_view(lines, _ENDED_LAP), clock_time)
        self._laps.on_timing(_view(lines, _NEW_LAP), clock_time)
        self._gaps.on_timing(data, clock_time)
        self._status.on_timing(data, clock_time)
        self._standings.on_timing(data, clock_time)
