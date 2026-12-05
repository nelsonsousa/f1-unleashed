"""Gaps."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus


def _parse_ms(s: Any) -> Optional[int]:
    if not isinstance(s, str) or ":" not in s:
        return None
    try:
        mm, rest = s.split(":")
        sec, _, ms = rest.partition(".")
        return int(mm) * 60000 + int(sec) * 1000 + int((ms or "0").ljust(3, "0")[:3])
    except (ValueError, IndexError):
        return None


def _fmt_gap(ms: int) -> str:
    return f"{'+' if ms >= 0 else '-'}{abs(ms) / 1000:.3f}"


def _gap_band(secs: float, cap_orange: bool = False) -> str:
    """Gap band."""
    if secs < 0.2:
        return "blue"
    if secs < 0.5:
        return "green"
    if secs < 1.0:
        return "yellow"
    if cap_orange or secs < 2.0:
        return "orange"
    return "red"


def _secs(s: Any) -> Optional[float]:
    """Secs."""
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not s or "L" in s.upper():
        return None
    neg = s.startswith("-")
    body = s.lstrip("+-").strip()
    if not body:
        return None
    try:
        if ":" in body:
            mm, rest = body.split(":", 1)
            val = int(mm) * 60 + float(rest)
        else:
            val = float(body)
    except ValueError:
        return None
    return -val if neg else val


def _stats_timediff(stats: Any, key: str) -> Optional[str]:
    entries = stats.values() if isinstance(stats, dict) else stats
    val = None
    present = False
    for e in entries:
        if isinstance(e, dict) and key in e:
            present = True
            if e[key]:
                val = e[key]
    if val is not None:
        return val
    return "" if present else None


def _gap_delta_colour(delta: float) -> str:
    if delta <= -1.0:  return "purple"
    if delta <= -0.5:  return "blue"
    if delta <= -0.25: return "green"
    if delta < 0.25:   return "white"
    return "yellow"


_INT_BND = (0.25, 0.5, 1.0)
_INT_HYST = 0.0
_INT_CLOSE = {0: "purple", 1: "blue", 2: "green"}
_INT_OPEN = {0: "yellow", 1: "yellow", 2: "yellow"}
_WARM = frozenset(_INT_OPEN.values())
_INT_SETTLE = 2


def _int_band(iv: float, cur: Optional[int]) -> int:
    if cur is None:
        return 3 if iv > 1.0 else 2 if iv >= 0.5 else 1 if iv >= 0.25 else 0
    b = cur
    while b < 3 and iv > _INT_BND[b] + _INT_HYST:
        b += 1
    while b > 0 and iv < _INT_BND[b - 1] - _INT_HYST:
        b -= 1
    return b


class DriverGaps:
    """Driver gaps."""

    def __init__(self, bus: SessionMessageBus, session_type: str):
        self._bus = bus
        self._session_type = session_type
        self._is_race = session_type == "race"
        self._is_qualifying = session_type == "qualifying"
        self._cutoff_time_ms: Optional[int] = None
        self._session_part: Optional[int] = None
        self._pos: dict[str, int] = {}
        self._knocked: dict[str, bool] = {}
        self._best_ms: dict[str, int] = {}
        self._gap_p1: dict[str, str] = {}
        self._seen: set[str] = set()
        self._elim_gap: dict[str, str] = {}
        self._last_gap: dict[str, dict] = {}
        self._last_int: dict[str, Any] = {}
        self._laps: dict[str, int] = {}
        self._race_pos: dict[str, int] = {}
        self._gap_latest: dict[str, float] = {}
        self._gap_at_lap: dict[str, float] = {}
        self._gap_trend: dict[str, str] = {}
        self._int_band: dict[str, Optional[int]] = {}
        self._int_trend: dict[str, str] = {}
        self._int_pos: dict[str, Optional[int]] = {}
        self._int_hold: dict[str, int] = {}

    def on_timing(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        lines = data.get("Lines")
        if not isinstance(lines, dict):
            lines = {}
        if self._is_qualifying:
            self._handle_quali(data, lines, clock_time)
        elif self._is_race:
            self._handle_race(lines, clock_time)
        else:
            self._handle_practice(lines, clock_time)

    def _emit_gap(self, num: str, gap: Optional[str], cutoff: bool,
                  clock_time: datetime, trend: str = "", band: str = "") -> None:
        payload = {"gap": gap if gap is not None else "", "cutoff": cutoff,
                   "trend": trend, "band": band}
        if payload != self._last_gap.get(num):
            self._last_gap[num] = payload
            self._bus.emit(f"driverGap:{num}", payload, clock_time)

    def _handle_race(self, lines: dict, clock_time: datetime) -> None:
        for num, d in lines.items():
            if not isinstance(d, dict):
                continue
            if "Position" in d:
                try:
                    self._race_pos[num] = int(d["Position"])
                except (TypeError, ValueError):
                    pass
            g = None
            if "GapToLeader" in d:
                g = d["GapToLeader"]
                gs = _secs(g)
                if gs is not None:
                    self._gap_latest[num] = gs
            if "NumberOfLaps" in d:
                try:
                    newlap = int(d["NumberOfLaps"])
                except (TypeError, ValueError):
                    newlap = None
                if newlap is not None:
                    old = self._laps.get(num)
                    self._laps[num] = newlap
                    if old is not None and newlap > old:
                        self._update_gap_trend(num, newlap)
            if g is not None:
                gt = self._gap_trend.get(num, "") if _secs(g) is not None else ""
                self._emit_gap(num, g, False, clock_time, gt)
            if "IntervalToPositionAhead" in d:
                v = d["IntervalToPositionAhead"]
                if isinstance(v, dict):
                    v = v.get("Value", "")
                if isinstance(v, str) and v.strip().upper().startswith("LAP"):
                    v = ""
                trend = self._int_state(num, _secs(v), self._race_pos.get(num))
                payload = {"interval": v, "trend": trend}
                if payload != self._last_int.get(num):
                    self._last_int[num] = payload
                    self._bus.emit(f"driverInt:{num}", payload, clock_time)

    def _update_gap_trend(self, num: str, newlap: int) -> None:
        cur = self._gap_latest.get(num)
        prev = self._gap_at_lap.get(num)
        if cur is not None and prev is not None and newlap >= 3:
            self._gap_trend[num] = _gap_delta_colour(cur - prev)
        else:
            self._gap_trend[num] = ""
        if cur is not None:
            self._gap_at_lap[num] = cur

    def _int_state(self, num: str, iv: Optional[float], pos: Optional[int]) -> str:
        if iv is None:
            self._int_band[num] = None
            self._int_trend[num] = ""
            self._int_pos[num] = pos
            self._int_hold[num] = 0
            return ""
        prev_b = self._int_band.get(num)
        nb = _int_band(iv, prev_b)
        prev_pos = self._int_pos.get(num)
        col = self._int_trend.get(num, "")
        if nb == 3:
            col = "white"; self._int_hold[num] = 0
        elif prev_pos is not None and pos is not None and pos > prev_pos:
            col = _INT_OPEN[nb]; self._int_hold[num] = 1
        elif prev_b is None or prev_b == 3:
            col = _INT_CLOSE[nb]; self._int_hold[num] = 0
        elif nb != prev_b:
            if nb < prev_b:
                col = _INT_CLOSE[nb]; self._int_hold[num] = 0
            else:
                col = _INT_OPEN[nb]; self._int_hold[num] = 1
        elif col in _WARM:
            h = self._int_hold.get(num, 1) + 1
            self._int_hold[num] = h
            if h > _INT_SETTLE:
                col = _INT_CLOSE[nb]
        self._int_band[num] = nb
        self._int_trend[num] = col
        self._int_pos[num] = pos
        return col

    def _handle_practice(self, lines: dict, clock_time: datetime) -> None:
        for num, d in lines.items():
            if not isinstance(d, dict):
                continue
            if "TimeDiffToFastest" in d:
                g = d["TimeDiffToFastest"]
                gs = _secs(g)
                band = _gap_band(gs) if gs is not None and gs > 0 else ""
                self._emit_gap(num, g, False, clock_time, band=band)

    def _cutoff_position(self) -> Optional[int]:
        if self._session_part == 1:
            return 16
        if self._session_part == 2:
            return 10
        return None

    def _handle_quali(self, data: dict, lines: dict, clock_time: datetime) -> None:
        changed = False
        if "CutOffTime" in data:
            ms = _parse_ms(data["CutOffTime"])
            if ms != self._cutoff_time_ms:
                self._cutoff_time_ms = ms; changed = True
        if "SessionPart" in data and data["SessionPart"] != self._session_part:
            self._session_part = data["SessionPart"]; changed = True
            for n in list(self._seen):
                if not self._knocked.get(n):
                    self._gap_p1[n] = ""
                    self._best_ms.pop(n, None)

        for num, d in lines.items():
            if not isinstance(d, dict):
                continue
            self._seen.add(num)
            if "Position" in d:
                try:
                    p = int(d["Position"])
                    if p != self._pos.get(num):
                        self._pos[num] = p; changed = True
                except (TypeError, ValueError):
                    pass
            if "KnockedOut" in d:
                v = bool(d["KnockedOut"])
                if v != self._knocked.get(num):
                    self._knocked[num] = v; changed = True
            blt = d.get("BestLapTime")
            if isinstance(blt, dict) and "Value" in blt:
                if blt["Value"] == "":
                    if num in self._best_ms:
                        del self._best_ms[num]; changed = True
                else:
                    ms = _parse_ms(blt["Value"])
                    if ms is not None and ms != self._best_ms.get(num):
                        self._best_ms[num] = ms; changed = True
            stats = d.get("Stats")
            if isinstance(stats, (list, dict)):
                g = _stats_timediff(stats, "TimeDiffToFastest")
                if g is not None and g != self._gap_p1.get(num):
                    self._gap_p1[num] = g; changed = True

        if not changed:
            return
        cutoff_pos = self._cutoff_position()
        cutoff_best_ms = None
        if cutoff_pos is not None:
            for n, p in self._pos.items():
                if p == cutoff_pos:
                    cutoff_best_ms = self._best_ms.get(n)
                    break
        for num in self._seen:
            if self._knocked.get(num):
                if num not in self._elim_gap:
                    prev = (self._last_gap.get(num) or {}).get("gap")
                    if prev:
                        self._elim_gap[num] = prev
                    else:
                        bms = self._best_ms.get(num)
                        self._elim_gap[num] = (_fmt_gap(bms - cutoff_best_ms)
                                               if bms is not None and cutoff_best_ms is not None else "")
                self._emit_gap(num, self._elim_gap[num], False, clock_time)
                continue
            in_zone = (cutoff_pos is not None
                       and self._pos.get(num, 0) > cutoff_pos)
            band = ""
            if self._pos.get(num) == 1:
                gap = ""
            elif in_zone:
                bms = self._best_ms.get(num)
                gap = (_fmt_gap(bms - cutoff_best_ms)
                       if bms is not None and cutoff_best_ms is not None else "")
            else:
                gap = self._gap_p1.get(num, "")
                gs = _secs(gap)
                band = _gap_band(gs, cap_orange=True) if gs is not None and gs > 0 else ""
            self._emit_gap(num, gap, in_zone, clock_time, band=band)
