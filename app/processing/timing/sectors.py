"""Sectors."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus

SEGMENT_COLORS = {
    0: None,
    2048: "#ffd700",
    2049: "#00ff00",
    2050: "#00ff00",
    2051: "#ff00ff",
    2052: "#ff00ff",
    2064: "#ffffff",
}


def _segment_color(status: Any) -> Optional[str]:
    try:
        return SEGMENT_COLORS.get(int(status))
    except (TypeError, ValueError):
        return None


def _empty_sectors() -> list:
    return [{"value": None, "overallFastest": False, "personalFastest": False, "segments": []}
            for _ in range(3)]


class SectorTiming:
    """Sector timing."""

    def __init__(self, bus: SessionMessageBus, session_type: str):
        self._bus = bus
        self._session_type = session_type
        self._is_race = session_type == "race"
        self._sectors: dict[str, list] = {}
        self._status: dict[str, Optional[str]] = {}
        self._cls_lap: dict[str, dict] = {}
        self._current_lap: dict[str, Any] = {}
        self._display_lap: dict[str, Any] = {}
        self._mini_display_lap: dict[str, Any] = {}
        self._part: Optional[int] = None
        self._started = False
        self._pending_roll: dict[str, bool] = {}
        self._seg_counts: list[int] = [0, 0, 0]
        self._emitted_lap: dict[str, Any] = {}

    def on_status(self, num: str, data: Any, clock_time: datetime) -> None:
        st = data if isinstance(data, str) else None
        if st != self._status.get(num):
            self._status[num] = st
            if num in self._sectors:
                self._emit(num, clock_time)

    def on_classification(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict):
            lap = data.get("lap")
            if isinstance(lap, int) and self._cls_lap.setdefault(num, {}).get(lap) != data.get("type"):
                self._cls_lap[num][lap] = data.get("type")
                if num in self._sectors:
                    self._emit(num, clock_time)

    def on_laps(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and data.get("currentLap") is not None:
            self._current_lap[num] = data["currentLap"]

    def on_session_status(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and data.get("Status") == "Started" and not self._started:
            self._started = True
            for num in list(self._sectors):
                self._display_lap[num] = 1
                self._mini_display_lap[num] = 1
                self._pending_roll[num] = False
                self._emit(num, clock_time)

    def _suppress_mode(self, num: str):
        """Suppress mode."""
        if self._is_race and not self._started:
            return ("white", "white")
        st = self._status.get(num)
        if st in ("DSQ", "ELIMINATED"):
            return ("blank", "blank")
        if st in ("RET", "STOP"):
            return ("white", "white")
        sector_mode, _ = self._suppresses(num, self._display_lap.get(num))
        _, mini_mode = self._suppresses(num, self._mini_display_lap.get(num))
        return (sector_mode, mini_mode)

    def _suppresses(self, num: str, lap: Any):
        """Suppresses."""
        dcls = self._cls_lap.get(num, {}).get(lap)
        if dcls == "CHECKERED":
            return ("white", "white")
        if not self._is_race and dcls in ("OUT", "PIT", "SLOW"):
            return ("white", "white")
        return (None, None)

    def on_qualifying_part(self, data: Any, clock_time: datetime) -> None:
        """On qualifying part."""
        part = data if isinstance(data, int) else None
        if part is None or part == self._part:
            return
        self._part = part
        for num in list(self._sectors.keys()):
            self._sectors[num] = _empty_sectors()
            self._emit(num, clock_time)

    def on_timing(self, data: Any, clock_time: datetime) -> None:
        lines = data.get("Lines") if isinstance(data, dict) else None
        if not isinstance(lines, dict):
            return
        for num, d in lines.items():
            if not isinstance(d, dict):
                continue
            sectors = self._sectors.setdefault(num, _empty_sectors())
            if self._display_lap.get(num) is None:
                self._display_lap[num] = self._current_lap.get(num)
            if self._mini_display_lap.get(num) is None:
                self._mini_display_lap[num] = self._current_lap.get(num)

            changed = False
            seg_painted = False
            seg_counts: dict = {}
            seg_updates: list = []
            sp = d.get("Sectors")
            if sp:
                items = sp.items() if isinstance(sp, dict) else enumerate(sp)
                for idx, sec in items:
                    if not isinstance(sec, dict):
                        continue
                    i = int(idx)
                    if i >= 3:
                        continue
                    s = sectors[i]
                    if "Value" in sec:
                        if sec["Value"]:
                            s["value"] = sec["Value"]
                            self._pending_roll[num] = True
                        else:
                            if self._pending_roll.get(num):
                                dl = self._display_lap.get(num)
                                self._display_lap[num] = (dl + 1) if dl is not None else self._current_lap.get(num)
                                self._pending_roll[num] = False
                            s["value"] = None
                            s["overallFastest"] = False
                            s["personalFastest"] = False
                            s["segments"] = []
                        changed = True
                    if "OverallFastest" in sec:
                        s["overallFastest"] = bool(sec["OverallFastest"]); changed = True
                    if "PersonalFastest" in sec:
                        s["personalFastest"] = bool(sec["PersonalFastest"]); changed = True
                    segp = sec.get("Segments")
                    if segp:
                        if isinstance(segp, list):
                            seg_counts[i] = len(segp)
                        seg_items = segp.items() if isinstance(segp, dict) else enumerate(segp)
                        for sidx, seg in seg_items:
                            if not isinstance(seg, dict):
                                continue
                            si = int(sidx)
                            while len(s["segments"]) <= si:
                                s["segments"].append(None)
                            if "Status" in seg:
                                s["segments"][si] = _segment_color(seg["Status"])
                                changed = True; seg_painted = True
                                seg_updates.append([i, si, bool(seg["Status"])])
            if seg_painted and self._mini_display_lap.get(num) != self._current_lap.get(num):
                self._mini_display_lap[num] = self._current_lap.get(num)
            if changed:
                self._emit(num, clock_time)
            if seg_updates or seg_counts:
                self._bus.emit(f"driverSegments:{num}",
                               {"counts": seg_counts, "updates": seg_updates}, clock_time)

    def _emit(self, num: str, clock_time: datetime) -> None:
        dl = self._display_lap.get(num)
        if self._emitted_lap.get(num) != dl:
            self._emitted_lap[num] = dl
            self._bus.emit(f"driverSectorLap:{num}", dl, clock_time)
        sec = self._sectors[num]
        sector_mode, mini_mode = self._suppress_mode(num)
        if sector_mode == "blank":
            payload = [{"value": None, "overallFastest": False, "personalFastest": False, "white": False}
                       for _ in range(3)]
        else:
            white = sector_mode == "white"
            payload = [{"value": s["value"], "overallFastest": s["overallFastest"],
                        "personalFastest": s["personalFastest"], "white": white} for s in sec]
        self._bus.emit(f"driverSectors:{num}", payload, clock_time)
        mini = []
        for i, s in enumerate(sec):
            self._seg_counts[i] = max(self._seg_counts[i], len(s["segments"]))
            cnt = self._seg_counts[i]
            if mini_mode == "white":
                mini.append(["#ffffff" if seg else None for seg in s["segments"]]
                            + [None] * (cnt - len(s["segments"])))
            elif mini_mode == "blank":
                mini.append([None] * cnt)
            else:
                mini.append(list(s["segments"]) + [None] * (cnt - len(s["segments"])))
        self._bus.emit(f"driverMiniSectors:{num}", mini, clock_time)
