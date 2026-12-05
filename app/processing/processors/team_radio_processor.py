"""Team radio processor."""

import os
from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor


def _parse_utc(s: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return None


class TeamRadioProcessor(Processor):
    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._seen: set[str] = set()

    def subscribe(self) -> None:
        self._bus.on("TeamRadio", self._handle)

    def _handle(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        caps = data.get("Captures")
        backlog = isinstance(caps, list)
        if backlog:
            items = caps
        elif isinstance(caps, dict):
            items = list(caps.values())
        else:
            return
        for c in items:
            if not isinstance(c, dict):
                continue
            path = c.get("Path")
            if not path or path in self._seen:
                continue
            self._seen.add(path)
            if backlog:
                continue
            utc = _parse_utc(c.get("Utc")) or clock_time
            self._bus.emit("teamRadio", {
                "num": str(c.get("RacingNumber") or ""),
                "file": os.path.basename(path),
                "utc": c.get("Utc") or "",
            }, utc)
