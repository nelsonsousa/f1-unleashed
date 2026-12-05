"""Laps."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus


def _parse_ms(s: str) -> Optional[int]:
    """Parse ms."""
    if not isinstance(s, str) or ":" not in s:
        return None
    try:
        mm, rest = s.split(":")
        sec, _, ms = rest.partition(".")
        return int(mm) * 60000 + int(sec) * 1000 + int((ms or "0").ljust(3, "0")[:3])
    except (ValueError, IndexError):
        return None


class LapTiming:

    def __init__(self, bus: SessionMessageBus, session_type: str):
        self._bus = bus
        self._session_type = session_type
        self._is_race = session_type == "race"
        self._is_quali = session_type == "qualifying"
        self._started = False
        self._race_nol_base: Optional[int] = None
        self._pos: dict[str, int] = {}
        self._nol: dict[str, int] = {}
        self._laps: dict[str, dict[int, dict]] = {}
        self._lap_part: dict[str, dict[int, Any]] = {}
        self._pending: dict[str, list[dict]] = {}
        self._best: dict[str, dict] = {}
        self._session_best: dict[str, dict] = {}
        self._part: Optional[int] = None
        self._knocked: dict[str, bool] = {}
        self._pb: dict[str, bool] = {}
        self._ob: dict[str, bool] = {}
        self._sticky_ll: dict[str, dict] = {}
        self._part_fastest_ms: Optional[int] = None
        self._best_colour: dict[str, Optional[str]] = {}
        self._frozen_best: dict[str, dict] = {}
        self._current_race_lap: Optional[int] = None
        self._total_race_laps: Optional[int] = None
        self._roster: set[str] = set()

    def on_driver_list(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict):
            self._roster |= {k for k in data if isinstance(k, str)}

    def on_qualifying_part(self, data: Any, clock_time: datetime) -> None:
        """On qualifying part."""
        part = data if isinstance(data, int) else None
        if part is None or part == self._part:
            return
        self._part = part
        self._frozen_best = dict(self._best)
        removed = [n for n in self._best if not self._knocked.get(n)]
        self._best = {n: b for n, b in self._best.items() if self._knocked.get(n)}
        self._part_fastest_ms = None
        for num in removed:
            self._emit_best_colour(num, clock_time)
        for num in list(self._laps.keys()):
            self._emit(num, clock_time)

    def on_session_status(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and data.get("Status") == "Started":
            first = not self._started
            self._started = True
            if first and self._is_race:
                for num in sorted(self._roster or set(self._nol) | set(self._laps)):
                    self._emit(num, clock_time)

    def on_lap_count(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        if data.get("TotalLaps"):
            self._total_race_laps = data["TotalLaps"]
        if "CurrentLap" in data:
            self._current_race_lap = data["CurrentLap"]
            self._bus.emit("raceLaps", {
                "currentLap": self._current_race_lap,
                "totalLaps": self._total_race_laps,
            }, clock_time)

    def _completed(self, nol: Optional[int]) -> int:
        """Completed."""
        if nol is None:
            return 0
        if self._is_race:
            base = self._race_nol_base if self._race_nol_base is not None else 1
            return max(0, nol - base)
        return nol - 1

    def on_timing(self, data: Any, clock_time: datetime) -> None:
        lines = data.get("Lines") if isinstance(data, dict) else None
        if not isinstance(lines, dict):
            return
        pos_changed = False
        newly_knocked = []
        for num, d in lines.items():
            if isinstance(d, dict):
                self._capture_flags(num, d)
                if "KnockedOut" in d:
                    kv = bool(d["KnockedOut"])
                    if kv != self._knocked.get(num):
                        pos_changed = True
                        if kv:
                            newly_knocked.append(num)
                    self._knocked[num] = kv
                if "Position" in d:
                    try:
                        p = int(d["Position"])
                    except (TypeError, ValueError):
                        p = None
                    if p is not None and p != self._pos.get(num):
                        self._pos[num] = p
                        pos_changed = True
        if not self._started:
            return
        changed = set()
        for num, d in lines.items():
            if isinstance(d, dict) and self._process(num, d, clock_time):
                changed.add(num)
        for num in sorted(changed):
            self._emit(num, clock_time)
        if pos_changed and self._is_quali:
            self._recompute_best_colours(clock_time)
            for num in newly_knocked:
                if num not in self._best and num in self._frozen_best:
                    self._best[num] = dict(self._frozen_best[num])
                self._emit_best_colour(num, clock_time)
                self._emit(num, clock_time)

    def _capture_flags(self, num: str, d: dict) -> None:
        """Capture flags."""
        llt = d.get("LastLapTime")
        if isinstance(llt, dict):
            if "PersonalFastest" in llt:
                self._pb[num] = bool(llt["PersonalFastest"])
            if "OverallFastest" in llt:
                self._ob[num] = bool(llt["OverallFastest"])

    def _process(self, num: str, d: dict, clock_time: datetime) -> bool:
        ll = None
        llt = d.get("LastLapTime")
        flag_only = False
        if isinstance(llt, dict):
            had_flag = False
            if "PersonalFastest" in llt:
                self._pb[num] = bool(llt["PersonalFastest"])
                had_flag = True
            if "OverallFastest" in llt:
                self._ob[num] = bool(llt["OverallFastest"])
                had_flag = True
            if llt.get("Value"):
                ll = {"time": llt["Value"],
                      "personalBest": self._pb.get(num, False),
                      "overallBest": self._ob.get(num, False)}
            elif had_flag and "Value" not in llt:
                flag_only = True
        changed = False
        advanced = False
        if "NumberOfLaps" in d:
            changed |= self._advance(num, int(d["NumberOfLaps"]), ll, clock_time)
            ll = None
            advanced = True
        if ll is not None:
            changed |= self._standalone(num, ll, clock_time)
        elif flag_only:
            changed |= self._apply_late_flags(num, clock_time)
        bt = d.get("BestLapTime")
        if isinstance(bt, dict) and "Value" in bt:
            changed |= self._reconcile_best(num, bt, clock_time)
        return changed

    def _advance(self, num: str, new_nol: int, bundled_ll: Optional[dict],
                 clock_time: datetime) -> bool:
        if self._is_race and self._started and self._race_nol_base is None:
            self._race_nol_base = new_nol - 1
        prev = self._nol.get(num)
        self._nol[num] = new_nol
        laps = self._laps.setdefault(num, {})
        new_c = self._completed(new_nol)
        prev_c = self._completed(prev)
        self._lap_part.setdefault(num, {}).setdefault(new_c + 1, self._part)
        if (prev_c >= 1 and laps.get(prev_c, {}).get("time") is None
                and num in self._sticky_ll):
            self._set_time(num, prev_c, self._sticky_ll[num], clock_time)
        for lap in range(max(prev_c, 0) + 1, new_c + 1):
            laps.setdefault(lap, {"time": None, "personalBest": False, "overallBest": False})
        if new_c > prev_c:
            if bundled_ll:
                self._set_time(num, new_c, bundled_ll, clock_time)
            elif self._pending.get(num):
                queue = self._pending[num]
                self._set_time(num, new_c, queue.pop(0), clock_time)
                if not queue:
                    del self._pending[num]
        return True

    def _standalone(self, num: str, ll: dict, clock_time: datetime) -> bool:
        c = self._completed(self._nol.get(num))
        laps = self._laps.get(num, {})
        if c >= 1 and laps.get(c, {}).get("time") is None:
            if not self._is_race and c == 1:
                self._pending.setdefault(num, []).append(ll)
                return False
            self._set_time(num, c, ll, clock_time)
            return True
        self._pending.setdefault(num, []).append(ll)
        return False

    def _set_time(self, num: str, lap: int, ll: dict, clock_time: datetime) -> None:
        part = self._lap_part.get(num, {}).get(lap, self._part)
        self._laps[num][lap] = {**ll, "part": part}
        ms = _parse_ms(ll["time"])
        if ms is None:
            return
        self._sticky_ll[num] = dict(ll)
        if ll.get("personalBest"):
            self._update_best(num, lap, ll["time"], ms, part, clock_time)

    def _update_best(self, num: str, lap: int, time: str, ms: int,
                     part: Optional[int], clock_time: datetime) -> None:
        """Update best."""
        if part == self._part and (num not in self._best or ms < self._best[num]["ms"]):
            self._best[num] = {"lap": lap, "time": time, "ms": ms, "part": part}
            if self._part_fastest_ms is None or ms < self._part_fastest_ms:
                self._part_fastest_ms = ms
                self._bus.emit("fastestLap", {"num": num, "lap": lap, "time": time}, clock_time)
                self._recompute_best_colours(clock_time)
            else:
                self._emit_best_colour(num, clock_time)
        if num not in self._session_best or ms < self._session_best[num]["ms"]:
            self._session_best[num] = {"lap": lap, "time": time, "ms": ms}

    def _best_lap_colour(self, delta_ms: int, cap_orange: bool = False) -> str:
        """Best lap colour."""
        s = delta_ms / 1000.0
        if s < 0.2:
            return "blue"
        if s < 0.5:
            return "green"
        if s < 1.0:
            return "yellow"
        if cap_orange or s < 2.0:
            return "orange"
        return "red"

    def _in_zone(self, num: str) -> bool:
        """In zone."""
        cut = 16 if self._part == 1 else 10 if self._part == 2 else None
        if cut is None or self._knocked.get(num):
            return False
        p = self._pos.get(num)
        return p is not None and p > cut

    def _compute_best_colour(self, num: str) -> Optional[str]:
        b = self._best.get(num)
        if not b:
            return None
        if self._is_quali and self._knocked.get(num):
            return "white"
        if self._part_fastest_ms is None:
            return None
        if self._is_quali and self._in_zone(num):
            return "red"
        if b["ms"] <= self._part_fastest_ms:
            return "purple"
        return self._best_lap_colour(b["ms"] - self._part_fastest_ms,
                                     cap_orange=self._is_quali)

    def _emit_best_colour(self, num: str, clock_time: datetime) -> None:
        colour = self._compute_best_colour(num)
        if self._best_colour.get(num) == colour:
            return
        self._best_colour[num] = colour
        b = self._best.get(num)
        self._bus.emit(f"driverBestLapColour:{num}",
                       {"lap": b["lap"] if b else None, "colour": colour}, clock_time)

    def _recompute_best_colours(self, clock_time: datetime) -> None:
        """Recompute best colours."""
        for num in list(self._best.keys()):
            if self._part is not None and self._knocked.get(num):
                continue
            self._emit_best_colour(num, clock_time)

    def _reconcile_best(self, num: str, bt: dict, clock_time: datetime) -> bool:
        """Reconcile best."""
        v = bt.get("Value")
        cur = self._best.get(num)
        if v == "" or v is None:
            if cur is None:
                return False
            del self._best[num]
            self._emit_best_colour(num, clock_time)
            self._reprice(clock_time)
            return True
        ms = _parse_ms(v)
        if ms is None or (cur is not None and cur["ms"] == ms):
            return False
        if cur is None:
            lap = self._lap_of_value(num, v)
            if lap is None:
                return False
            self._best[num] = {"lap": lap, "time": v, "ms": ms,
                               "part": self._lap_part.get(num, {}).get(lap, self._part)}
        elif ms > cur["ms"]:
            lap = bt.get("Lap")
            if lap is None:
                lap = self._lap_of_value(num, v)
            self._best[num] = {"lap": lap, "time": v, "ms": ms, "part": self._part}
        else:
            lap = bt.get("Lap")
            if lap is None:
                lap = self._lap_of_value(num, v)
            if lap is None:
                return False
            self._best[num] = {"lap": lap, "time": v, "ms": ms,
                               "part": self._lap_part.get(num, {}).get(lap, self._part)}
        self._reprice(clock_time)
        return True

    def _lap_of_value(self, num: str, time_str: str) -> Optional[int]:
        """Lap of value."""
        for lap, vv in self._laps.get(num, {}).items():
            if vv.get("time") == time_str and (
                    self._part is None or self._lap_part.get(num, {}).get(lap) == self._part):
                return lap
        return None

    def _reprice(self, clock_time: datetime) -> None:
        """Reprice."""
        active = {n: b["ms"] for n, b in self._best.items()
                  if not (self._part is not None and self._knocked.get(n))}
        new_ref = min(active.values()) if active else None
        if new_ref != self._part_fastest_ms:
            self._part_fastest_ms = new_ref
            if new_ref is not None:
                holder = min(active, key=active.get)
                b = self._best[holder]
                self._bus.emit("fastestLap", {"num": holder, "lap": b["lap"], "time": b["time"]}, clock_time)
        self._recompute_best_colours(clock_time)

    def _apply_late_flags(self, num: str, clock_time: datetime) -> bool:
        """Apply late flags."""
        if not (self._pb.get(num) or self._ob.get(num)):
            return False
        laps = self._laps.get(num, {})
        timed = [l for l, v in laps.items() if v.get("time")]
        if not timed:
            return False
        lap = max(timed)
        v = laps[lap]
        v["personalBest"] = self._pb.get(num, False)
        v["overallBest"] = self._ob.get(num, False)
        ms = _parse_ms(v["time"])
        if ms is None:
            return False
        self._update_best(num, lap, v["time"], ms, v.get("part"), clock_time)
        return True

    def _emit(self, num: str, clock_time: datetime) -> None:
        laps = self._laps.get(num, {})
        timed = [l for l, v in laps.items() if v.get("time")]
        if self._part is not None:
            timed = [l for l in timed if self._lap_part.get(num, {}).get(l) == self._part]
        last = max(timed) if timed else None
        best = self._best.get(num)
        overall = self._session_best.get(num)
        nol = self._nol.get(num)
        if nol is not None:
            current_lap = self._completed(nol) + 1
        elif self._is_race and self._started:
            current_lap = 1
        else:
            current_lap = None
        self._bus.emit(f"driverLaps:{num}", {
            "currentLap": current_lap,
            "lastLap": ({"lap": last, **laps[last]} if last is not None else None),
            "bestLap": ({"lap": best["lap"], "time": best["time"], "part": best.get("part")} if best else None),
            "overallBestLap": ({"lap": overall["lap"], "time": overall["time"]} if overall else None),
        }, clock_time)
