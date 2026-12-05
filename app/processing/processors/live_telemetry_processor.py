from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor

MAX_SPEED_KMH = 432.0
MAX_PERCENT = 100.0

CHANNEL_KEYS = ("speed", "rpm", "gear", "throttle", "brake")


def valid_car(num: Any) -> bool:
    try:
        return int(num) <= 99
    except (TypeError, ValueError):
        return False


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def read_channels(channels: dict) -> Optional[dict]:
    speed = channels.get("2")
    throttle = channels.get("4")
    brake = channels.get("5")
    if not _number(speed) or not 0.0 <= speed <= MAX_SPEED_KMH:
        return None
    for percent in (throttle, brake):
        if percent is not None and (not _number(percent) or not 0.0 <= percent <= MAX_PERCENT):
            return None
    return {"speed": speed, "rpm": channels.get("0"), "gear": channels.get("3"),
            "throttle": throttle, "brake": brake}


class LiveTelemetryProcessor(Processor):
    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._start: Optional[datetime] = None
        self._last_good: dict[str, int] = {}

    def subscribe(self) -> None:
        self._bus.on("CarData.z", self._on_car_data)

    def _rel_ms(self, clock_time: datetime) -> int:
        if self._start is None:
            self._start = self._bus.session_start or clock_time
        return int((clock_time - self._start).total_seconds() * 1000)

    def _on_car_data(self, data: Any, clock_time: datetime) -> None:
        offset_ms = self._rel_ms(clock_time)
        entries = data.get("Entries") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return
        batch: list[tuple[str, Any]] = []
        for entry in entries:
            cars = entry.get("Cars") if isinstance(entry, dict) else None
            if not isinstance(cars, dict):
                continue
            for num, car_data in cars.items():
                channels = car_data.get("Channels") if isinstance(car_data, dict) else None
                if not valid_car(num) or not isinstance(channels, dict):
                    continue
                batch.append((f"liveTelemetry:{num}", self._row(num, channels, offset_ms)))
        if batch:
            self._bus.emit_batch(batch, clock_time)

    def _row(self, num: str, channels: dict, offset_ms: int) -> dict:
        values = read_channels(channels)
        if values is not None:
            self._last_good[num] = offset_ms
        last_good = self._last_good.get(num)
        row = dict(values) if values is not None else dict.fromkeys(CHANNEL_KEYS)
        row["offsetMs"] = offset_ms
        row["valid"] = values is not None
        row["lastGoodMs"] = last_good
        row["freshnessMs"] = offset_ms - last_good if last_good is not None else None
        return row
