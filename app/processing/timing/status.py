"""Status."""

import re
from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus

_FIELDS = (
    ("Retired", "retired"),
    ("Stopped", "stopped"),
    ("PitOut", "pitOut"),
    ("InPit", "inPit"),
)

_CAR_RX = re.compile(r"CAR\s*(\d+)", re.I)


class DriverStatus:

    def __init__(self, bus: SessionMessageBus, session_type: str):
        self._bus = bus
        self._session_type = session_type
        self._is_race = session_type == "race"
        self._is_qualifying = session_type == "qualifying"
        self._flags: dict[str, dict] = {}
        self._last: dict[str, str] = {}
        self._finished: dict[str, bool] = {}
        self._knocked: set[str] = set()
        self._dsq: set[str] = set()
        self._pos: dict[str, int] = {}
        self._nol: dict[str, int] = {}
        self._chequered = False
        self._red = False
        self._lap_at_chequered: dict[str, int] = {}
        self._qualifying_part: Optional[int] = None

    def _status(self, num: str) -> str:
        if num in self._dsq:
            return "DSQ"
        if num in self._knocked:
            return "ELIMINATED"
        f = self._flags.get(num) or {}
        if f.get("retired"):
            return "RET"
        if f.get("stopped"):
            return "STOP"
        if f.get("pitOut"):
            return "OUT"
        if f.get("inPit"):
            return "PIT"
        if self._finished.get(num):
            return "CHECKERED"
        return "TRACK"

    def _emit(self, num: str, clock_time: datetime) -> None:
        status = self._status(num)
        if self._last.get(num) != status:
            self._last[num] = status
            self._bus.emit(f"driverStatus:{num}", status, clock_time)

    def on_timing(self, data: Any, clock_time: datetime) -> None:
        lines = data.get("Lines") if isinstance(data, dict) else None
        if not isinstance(lines, dict):
            return
        for num, d in lines.items():
            if not isinstance(d, dict):
                continue
            f = self._flags.setdefault(
                num, {"retired": False, "stopped": False, "pitOut": False, "inPit": False})
            touched = False
            before = dict(f)
            for src, key in _FIELDS:
                if src in d:
                    v = bool(d[src])
                    if f[key] != v:
                        f[key] = v
                        touched = True
            if f["inPit"] and f["pitOut"]:
                f["inPit"], f["pitOut"] = before["inPit"], before["pitOut"]
                touched = any(f[k] != before[k] for k in f)

            if "Position" in d:
                try:
                    self._pos[num] = int(d["Position"])
                except (TypeError, ValueError):
                    pass

            if self._is_qualifying and "KnockedOut" in d:
                ko = bool(d["KnockedOut"])
                if ko and num not in self._knocked:
                    self._knocked.add(num); touched = True
                elif not ko and num in self._knocked:
                    self._knocked.discard(num); touched = True

            crossed = False
            if "NumberOfLaps" in d:
                try:
                    nl = int(d["NumberOfLaps"])
                    if nl > self._nol.get(num, 0):
                        self._nol[num] = nl
                        crossed = True
                except (TypeError, ValueError):
                    pass

            if self._maybe_finish(num, crossed):
                touched = True
            if touched:
                self._emit(num, clock_time)

    def no_new_lap(self, num: str) -> bool:
        if self._red:
            return True
        return self._chequered and (num in self._lap_at_chequered or bool(self._finished.get(num)))

    def _maybe_finish(self, num: str, crossed: bool) -> bool:
        if not self._chequered or self._finished.get(num):
            return False
        if (self._flags.get(num) or {}).get("inPit"):
            self._finished[num] = True
            return True
        if crossed and num in self._lap_at_chequered:
            self._finished[num] = True
            return True
        return False

    def on_track_status(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        self._red = data.get("status") == "red"
        if data.get("status") != "finished" or self._chequered:
            return
        self._chequered = True
        if self._is_race:
            running = sorted(
                (n for n, p in self._pos.items() if p < 99),
                key=lambda n: self._pos[n],
            )
            if not running:
                return
            self._finished[running[0]] = True
            for n in running[1:]:
                self._lap_at_chequered[n] = self._nol.get(n, 0)
            for n in running:
                self._emit(n, clock_time)
        else:
            for n, f in self._flags.items():
                self._lap_at_chequered[n] = self._nol.get(n, 0)
                if f.get("inPit"):
                    self._finished[n] = True
            for n in list(self._flags):
                self._emit(n, clock_time)

    @staticmethod
    def _cars_in(msg: dict) -> list[str]:
        text = msg.get("Message", "") or ""
        cars = [m.group(1) for m in _CAR_RX.finditer(text)]
        if not cars and msg.get("RacingNumber") is not None:
            cars = [str(msg["RacingNumber"])]
        return cars

    def on_rcm(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        messages = data.get("Messages")
        if isinstance(messages, dict):
            items = list(messages.values())
        elif isinstance(messages, list):
            items = messages
        else:
            return
        dsq_changed: set[str] = set()
        for msg in items:
            if not isinstance(msg, dict):
                continue
            text = msg.get("Message", "") or ""
            upper = text.upper()
            if (msg.get("Flag") == "BLACK"
                    or ("BLACK FLAG" in upper and "BLACK AND WHITE" not in upper)):
                for n in self._cars_in(msg):
                    if n not in self._dsq:
                        self._dsq.add(n)
                        dsq_changed.add(n)
        for n in dsq_changed:
            self._emit(n, clock_time)

    def on_qualifying_part(self, data: Any, clock_time: datetime) -> None:
        if not (isinstance(data, int) and 1 <= data <= 3):
            return
        if self._qualifying_part is None:
            self._qualifying_part = data
            return
        if data != self._qualifying_part:
            self._qualifying_part = data
            self._chequered = False
            self._lap_at_chequered = {}
            affected = [n for n, v in self._finished.items() if v]
            self._finished = {}
            for n in affected:
                self._emit(n, clock_time)
