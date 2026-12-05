"""Standings."""

from datetime import datetime
from typing import Any, Optional

from app import settings as settings_store
from app.processing.message_bus import SessionMessageBus

def get_team_colors() -> dict[str, str]:
    return settings_store.get("teamColors.byCarNumber", {}) or {}


def get_default_car_color() -> str:
    return settings_store.get("teamColors.default", "#888888")


class Standings:
    """Standings."""

    def __init__(self, bus: SessionMessageBus, session_type: str):
        self._bus = bus
        self._session_type = session_type
        self._is_qualifying = session_type == "qualifying"
        self._pos: dict[str, int] = {}
        self._eliminated: set[str] = set()
        self._is_sprint_quali = False
        self._qualifying_part: Optional[int] = None
        self._last_order: list[dict] = []

    def on_timing(self, data: Any, clock_time: datetime) -> None:
        lines = data.get("Lines") if isinstance(data, dict) else None
        if not isinstance(lines, dict):
            return
        order_changed = False
        elim_changed = False
        for num, d in lines.items():
            if not isinstance(d, dict):
                continue
            if "Position" in d:
                try:
                    p = int(d["Position"])
                    if p != self._pos.get(num):
                        self._pos[num] = p
                        order_changed = True
                except (TypeError, ValueError):
                    pass
            if self._is_qualifying and "KnockedOut" in d:
                ko = bool(d["KnockedOut"])
                if ko and num not in self._eliminated:
                    self._eliminated.add(num); elim_changed = True
                elif not ko and num in self._eliminated:
                    self._eliminated.discard(num); elim_changed = True

        if order_changed:
            self._emit_standings(clock_time)
        if elim_changed:
            self._emit_qualifying_segment(clock_time)

    def _emit_standings(self, clock_time: datetime) -> None:
        drivers = [
            {"num": num, "position": p}
            for num, p in sorted(self._pos.items(), key=lambda kv: kv[1])
            if p < 99
        ]
        if drivers != self._last_order:
            self._last_order = drivers
            self._bus.emit("standings", {"drivers": drivers}, clock_time)

    def on_qualifying_part(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, int) and 1 <= data <= 3 and data != self._qualifying_part:
            self._qualifying_part = data
            self._emit_qualifying_segment(clock_time)

    def on_session_info(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        name = (data.get("Name") or "").lower()
        if "sprint qualifying" in name or "sprint shootout" in name:
            self._is_sprint_quali = True

    def _emit_qualifying_segment(self, clock_time: datetime) -> None:
        if self._qualifying_part is None:
            return
        prefix = "S" if self._is_sprint_quali else ""
        self._bus.emit("qualifyingSegment", {
            "segment": f"{prefix}Q{self._qualifying_part}",
            "eliminated": sorted(self._eliminated),
            "isSprintQuali": self._is_sprint_quali,
        }, clock_time)
