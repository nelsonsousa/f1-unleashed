"""Lag probe processor."""

from datetime import datetime

from app import lag_log
from app.processing.processors.base import Processor


class LagProbeProcessor(Processor):
    def __init__(self, bus, session_type: str):
        super().__init__(bus, session_type)

    def subscribe(self) -> None:
        if lag_log.enabled():
            self._bus.tap(self._on_message)

    def _on_message(self, topic: str, data, clock_time: datetime) -> None:
        offset_ms = int((clock_time - self._bus.session_start).total_seconds() * 1000)
        if lag_log.tracked(topic, offset_ms) and topic.startswith(lag_log.SAMPLED_PREFIXES):
            lag_log.record("emit", topic, clock_time, key=offset_ms, ao=offset_ms)
