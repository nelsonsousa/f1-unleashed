"""Track status processor."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor

_SESSION_STATUS_MAP = {
    "Inactive":  ("inactive", "--"),
    "Started":   ("green",    "GREEN FLAG"),
    "Aborted":   ("red",      "RED FLAG"),
    "Finished":  ("finished", "CHECKERED FLAG"),
    "Finalised": ("finished", "SESSION FINISHED"),
    "Ends":      ("finished", "SESSION ENDED"),
}

_STATUS_COLOUR = {
    "green": "green", "red": "red", "sc": "yellow", "vsc": "yellow",
    "finished": "chequered", "inactive": "clear",
}
_STATUS_EVENT = {
    "green": "GREEN", "red": "RED", "sc": "SC", "vsc": "VSC",
    "finished": "CHEQUERED",
}


class TrackStatusProcessor(Processor):

    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._status: str = ""
        self._message: str = ""
        self._event_colour: Optional[str] = None

    def subscribe(self) -> None:
        self._bus.on("SessionStatus", self._handle_session_status)
        self._bus.on("TrackStatus", self._handle_track_status)
        self._bus.on("RaceControlMessages", self._handle_rcm)

    def _handle_session_status(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        if "Status" in data:
            self._bus.emit("sessionStatus", data, clock_time)
        entry = _SESSION_STATUS_MAP.get(data.get("Status"))
        if entry:
            self._set(entry[0], entry[1], clock_time)

    def _handle_track_status(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        msg = data.get("Message")
        racing = self._status in ("green", "sc", "vsc")
        if msg == "SCDeployed" and racing:
            self._set("sc", "SC DEPLOYED", clock_time)
        elif msg == "VSCDeployed" and racing:
            self._set("vsc", "VSC DEPLOYED", clock_time)
        elif msg == "VSCEnding" and racing:
            self._set("vsc", "VSC ENDING", clock_time)
        elif msg == "AllClear" and self._status in ("sc", "vsc"):
            self._set("green", "GREEN FLAG", clock_time)

    def _handle_rcm(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        messages = data.get("Messages")
        if isinstance(messages, dict):
            items = list(messages.values())
        elif isinstance(messages, list):
            items = messages
        else:
            return
        for m in items:
            if not isinstance(m, dict) or m.get("Category") != "SafetyCar":
                continue
            if m.get("Mode") != "SAFETY CAR" or self._status not in ("green", "sc", "vsc"):
                continue
            status = m.get("Status")
            if status == "DEPLOYED":
                self._set("sc", "SC DEPLOYED", clock_time)
            elif status == "IN THIS LAP":
                self._set("sc", "SC IN THIS LAP", clock_time)

    def _set(self, status: str, message: str, clock_time: datetime) -> None:
        if status == self._status and message == self._message:
            return
        self._status = status
        self._message = message
        self._bus.emit("trackStatus", {"status": status, "message": message}, clock_time)

        colour = _STATUS_COLOUR.get(status, "clear")
        if colour != self._event_colour:
            self._event_colour = colour
            token = _STATUS_EVENT.get(status)
            if token:
                self._bus.emit("event", token, clock_time)
