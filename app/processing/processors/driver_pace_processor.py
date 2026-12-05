"""Driver pace processor."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor

NON_REPRESENTATIVE = {"PIT", "OUT", "STOP"}


def _parse_ms(s: Any) -> Optional[int]:
    if not isinstance(s, str) or ":" not in s:
        return None
    try:
        mm, rest = s.split(":")
        sec, _, ms = rest.partition(".")
        return int(mm) * 60000 + int(sec) * 1000 + int((ms or "0").ljust(3, "0")[:3])
    except (ValueError, IndexError):
        return None


class DriverPaceProcessor(Processor):
    """Driver pace processor."""

    def __init__(self, bus: SessionMessageBus, session_type: str):
        super().__init__(bus, session_type)
        self._is_race = session_type == "race"
        self._is_quali = session_type == "qualifying"
        self._is_pq = session_type in ("practice", "qualifying")
        self._cls: dict[str, dict[int, str]] = {}
        self._last: dict[str, dict] = {}
        self._colour: dict[str, Optional[str]] = {}
        self._status: dict[str, Optional[str]] = {}
        self._started = False
        self._best: dict[str, dict] = {}
        self._part: Optional[int] = None
        self._ref_ms: Optional[int] = None
        self._bubble_ms: Optional[int] = None

    def subscribe(self) -> None:
        if self._is_race:
            self._bus.on("driverLaps:*", self._on_race_laps, priority=1)
            self._bus.on("driverLapClassification:*", self._on_race_cls, priority=1)
            self._bus.on("driverStatus:*", self._on_race_status, priority=1)
            self._bus.on("sessionStatus", self._on_session_status, priority=1)
        elif self._is_pq:
            self._bus.on("driverLaps:*", self._on_pq_laps, priority=1)
            self._bus.on("driverLapClassification:*", self._on_pq_cls, priority=1)
            self._bus.on("driverStatus:*", self._on_pq_status, priority=1)
            self._bus.on("qualifyingPart", self._on_part, priority=1)

    def _on_race_status(self, num: str, data: Any, clock_time: datetime) -> None:
        st = data if isinstance(data, str) else None
        if st != self._status.get(num):
            self._status[num] = st
            self._race_emit_colour(num, clock_time)

    def _on_session_status(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and data.get("Status") == "Started" and not self._started:
            self._started = True
            self._race_recompute_all(clock_time)

    def _race_representative(self, num: str, lap: Optional[int]) -> bool:
        if lap is None:
            return False
        return self._cls.get(num, {}).get(lap, "") not in NON_REPRESENTATIVE

    def _race_band(self, delta_ms: int) -> str:
        if delta_ms <= 0:
            return "purple"
        s = delta_ms / 1000.0
        if s <= 0.250:
            return "blue"
        if s <= 0.500:
            return "green"
        if s <= 1.000:
            return "yellow"
        if s <= 2.000:
            return "orange"
        return "red"

    def _on_race_cls(self, num: str, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        lap = data.get("lap")
        if not isinstance(lap, int):
            return
        self._cls.setdefault(num, {})[lap] = data.get("type", "")
        last = self._last.get(num)
        if last and last["lap"] == lap:
            self._race_recompute_all(clock_time)

    def _on_race_laps(self, num: str, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        ll = data.get("lastLap")
        if not (isinstance(ll, dict) and ll.get("lap") is not None and ll.get("time")):
            return
        ms = _parse_ms(ll["time"])
        if ms is None:
            return
        lap = int(ll["lap"])
        self._last[num] = {"lap": lap, "ms": ms}
        self._race_recompute_all(clock_time)

    def _race_reference_ms(self) -> Optional[int]:
        times = [v["ms"] for n, v in self._last.items()
                 if self._race_representative(n, v["lap"])]
        return min(times) if times else None

    def _race_recompute_all(self, clock_time: datetime) -> None:
        for num in list(self._last):
            self._race_emit_colour(num, clock_time)

    def _race_emit_colour(self, num: str, clock_time: datetime) -> None:
        last = self._last.get(num)
        if not last:
            return
        cls = self._cls.get(num, {}).get(last["lap"])
        st = self._status.get(num)
        if not self._started:
            colour = "white"
        elif st == "DSQ":
            colour = "blank"
        elif st in ("RET", "STOP"):
            colour = "white"
        elif cls == "CHECKERED":
            colour = "white"
        else:
            ref = self._race_reference_ms()
            colour = "white" if ref is None else self._race_band(last["ms"] - ref)
        if self._colour.get(num) == colour:
            return
        self._colour[num] = colour
        self._bus.emit(f"driverPaceColour:{num}",
                       {"lap": last["lap"], "colour": colour}, clock_time)

    def _on_pq_status(self, num: str, data: Any, clock_time: datetime) -> None:
        st = data if isinstance(data, str) else None
        if st != self._status.get(num):
            self._status[num] = st
            self._pq_emit(num, clock_time)

    def _on_part(self, data: Any, clock_time: datetime) -> None:
        part = data if isinstance(data, int) else None
        if part == self._part:
            return
        self._part = part
        self._reprice(clock_time)

    def _on_pq_laps(self, num: str, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        ref_changed = False
        if "bestLap" in data:
            bl = data["bestLap"]
            if bl and bl.get("time"):
                ms = _parse_ms(bl["time"])
                if ms is not None and self._best.get(num, {}).get("ms") != ms:
                    self._best[num] = {"ms": ms, "part": bl.get("part")}
                    ref_changed = True
            elif num in self._best:
                del self._best[num]
                ref_changed = True
        last_changed = False
        if "lastLap" in data:
            ll = data["lastLap"]
            if ll and ll.get("time"):
                ms = _parse_ms(ll["time"])
                if ms is not None:
                    self._last[num] = {"lap": ll.get("lap"), "ms": ms}
                    last_changed = True
            elif num in self._last:
                del self._last[num]
                last_changed = True
        if ref_changed:
            self._reprice(clock_time)
        if ref_changed or last_changed:
            self._pq_emit(num, clock_time)

    def _on_pq_cls(self, num: str, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        lap = data.get("lap")
        if isinstance(lap, int):
            self._cls.setdefault(num, {})[lap] = data.get("type", "")
            self._pq_emit(num, clock_time)

    def _current_part_bests(self) -> list:
        return [b["ms"] for b in self._best.values()
                if self._part is None or b.get("part") == self._part]

    def _cutoff_pos(self) -> Optional[int]:
        return 16 if self._part == 1 else 10 if self._part == 2 else None

    def _reprice(self, clock_time: datetime) -> None:
        bests = self._current_part_bests()
        new_ref = min(bests) if bests else None
        cut = self._cutoff_pos()
        new_bubble = sorted(bests)[cut - 1] if cut is not None and len(bests) >= cut else None
        if new_ref == self._ref_ms and new_bubble == self._bubble_ms:
            return
        self._ref_ms = new_ref
        self._bubble_ms = new_bubble
        for num in list(self._last):
            self._pq_emit(num, clock_time)

    def _colour_for(self, num: str) -> Optional[str]:
        last = self._last.get(num)
        if not last:
            return None
        st = self._status.get(num)
        if st in ("DSQ", "ELIMINATED"):
            return "blank"
        if st in ("RET", "STOP"):
            return "white"
        cls = self._cls.get(num, {}).get(last["lap"])
        if cls in ("OUT", "PIT", "SLOW", "CHECKERED"):
            return "white"
        if self._ref_ms is None:
            return "white"
        ms = last["ms"]
        if ms <= self._ref_ms:
            return "purple"
        if self._is_quali and self._bubble_ms is not None and ms > self._bubble_ms:
            return "red"
        delta = (ms - self._ref_ms) / 1000.0
        if delta < 0.2:
            return "blue"
        if delta < 0.5:
            return "green"
        if delta < 1.0:
            return "yellow"
        if self._is_quali:
            return "orange"
        return "orange" if delta < 2.0 else "red"

    def _pq_emit(self, num: str, clock_time: datetime) -> None:
        colour = self._colour_for(num)
        if self._colour.get(num) == colour:
            return
        self._colour[num] = colour
        last = self._last.get(num)
        self._bus.emit(f"driverPaceColour:{num}",
                       {"lap": last["lap"] if last else None, "colour": colour}, clock_time)
