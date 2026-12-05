"""Race control processor."""

import re
from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor


def _flag_to_color(flag: str) -> str:
    flag = flag.upper()
    if flag == "RED":
        return "red"
    if flag in ("YELLOW", "DOUBLE YELLOW"):
        return "yellow"
    if flag in ("GREEN", "CLEAR"):
        return "green"
    if flag == "CHEQUERED":
        return "chequered"
    if flag == "BLUE":
        return "blue"
    if flag == "BLACK AND WHITE":
        return "blackAndWhite"
    return flag.lower()


_PENALTY_KEYWORDS = (
    "PENALTY",
    "DRIVE THROUGH",
    "STOP AND GO",
    "STOP/GO",
    "GRID DROP",
    "GRID PENALTY",
    "REPRIMAND",
)


def _is_penalty_message(message: str) -> bool:
    if not message:
        return False
    upper = message.upper()
    return any(kw in upper for kw in _PENALTY_KEYWORDS)


def _other_message_color(message: str) -> str:
    upper = (message or "").upper()
    if "UNDER INVESTIGATION" in upper:
        return "yellow"
    if (_is_penalty_message(message)
            and "NOTED" not in upper and "SERVED" not in upper
            and "WILL BE INVESTIGATED" not in upper):
        return "orange"
    return "clear"


_OVERTAKE_RE = re.compile(r"^OVERTAKE (ENABLED|DISABLED)$")
_GRIP_RE = re.compile(r"^(NORMAL|LOW) GRIP CONDITIONS$")


class RaceControlProcessor(Processor):
    """Race control processor."""

    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._yellow_sectors: set[int] = set()
        self._last_key: int = -1
        self._overtake_status: Optional[str] = None
        self._grip_status: Optional[str] = None

    def subscribe(self) -> None:
        self._bus.on("RaceControlMessages", self._handle)

    def _handle(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return

        messages = data.get("Messages") or data
        if not isinstance(messages, (dict, list)):
            return

        if isinstance(messages, dict):
            for key_str, msg in sorted(messages.items(), key=lambda x: int(x[0]) if x[0].isdigit() else 0):
                if not isinstance(msg, dict):
                    continue
                try:
                    idx = int(key_str)
                except (ValueError, TypeError):
                    idx = 0
                if idx <= self._last_key:
                    continue
                self._last_key = idx
                self._process_msg(msg, clock_time)
        else:
            for i, msg in enumerate(messages):
                if not isinstance(msg, dict):
                    continue
                if i <= self._last_key:
                    continue
                self._last_key = i
                self._process_msg(msg, clock_time)

    def _process_msg(self, msg: dict, clock_time: datetime) -> None:
        category = msg.get("Category", "")
        timestamp = msg.get("Utc", "")
        message = msg.get("Message", "")
        scope = (msg.get("Scope") or "").upper()
        flag = msg.get("Flag", "")

        if category == "Flag":
            color = _flag_to_color(flag)
        elif category == "SafetyCar":
            color = "yellow"
        else:
            color = _other_message_color(message)

        self._bus.emit("raceControlMessage", {
            "timestamp": timestamp,
            "color": color,
            "message": message,
        }, clock_time)

        self._handle_overtake_grip(message, clock_time)

        if category == "Flag":
            if scope == "SECTOR":
                sector = msg.get("Sector")
                if sector is not None:
                    sector = int(sector)
                    flag_upper = flag.upper()
                    if flag_upper in ("CLEAR", "GREEN"):
                        self._yellow_sectors.discard(sector)
                    elif flag_upper in ("YELLOW", "DOUBLE YELLOW"):
                        self._yellow_sectors.add(sector)
                self._bus.emit("yellowFlag",
                              sorted(self._yellow_sectors), clock_time)

            elif scope == "TRACK":
                flag_upper = flag.upper()
                if flag_upper in ("CLEAR", "GREEN"):
                    self._yellow_sectors.clear()
                    self._bus.emit("yellowFlag", [], clock_time)

    def _handle_overtake_grip(self, message: str, clock_time: datetime) -> None:
        upper = (message or "").upper().strip()

        m = _OVERTAKE_RE.match(upper)
        if m:
            status = m.group(1).lower()
            if status != self._overtake_status:
                self._overtake_status = status
                self._bus.emit("overtakeMode", status, clock_time)
            return

        m = _GRIP_RE.match(upper)
        if m:
            status = m.group(1).lower()
            if status != self._grip_status:
                self._grip_status = status
                self._bus.emit("straightMode", {"grip": status}, clock_time)

