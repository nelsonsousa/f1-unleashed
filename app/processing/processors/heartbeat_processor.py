"""Heartbeat processor."""

from datetime import datetime
from typing import Any

from app.processing.processors.base import Processor


class HeartbeatProcessor(Processor):
    def subscribe(self) -> None:
        self._bus.on("Heartbeat", self._on_heartbeat)

    def _on_heartbeat(self, data: Any, clock_time: datetime) -> None:
        self._bus.emit("heartbeat", {"utc": clock_time.isoformat()}, clock_time)
