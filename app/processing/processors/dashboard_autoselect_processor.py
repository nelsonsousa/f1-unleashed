"""Dashboard autoselect processor."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from app.processing.processors.base import Processor

HOLD_MS = 5000
AT_RISK_WINDOW_S = 300


def _remaining_s(s: Any) -> Optional[float]:
    """Remaining s."""
    if not isinstance(s, str) or ":" not in s:
        return None
    parts = s.split(":")
    try:
        if len(parts) == 3:
            h, m, sec = parts
            return int(h) * 3600 + int(m) * 60 + float(sec)
        if len(parts) == 2:
            m, sec = parts
            return int(m) * 60 + float(sec)
    except (ValueError, IndexError):
        return None
    return None


def _int_ms(s: Any) -> Optional[int]:
    """Int ms."""
    if not isinstance(s, str):
        return None
    s = s.strip()
    if not s or "L" in s.upper():
        return None
    body = s.lstrip("+-").strip()
    if not body:
        return None
    try:
        if ":" in body:
            mm, rest = body.split(":", 1)
            return int(round((int(mm) * 60 + float(rest)) * 1000))
        return int(round(float(body) * 1000))
    except (ValueError, IndexError):
        return None


class DashboardAutoSelectProcessor(Processor):
    def __init__(self, bus, session_type: str):
        super().__init__(bus, session_type)
        self._st = session_type
        self._dp: dict[str, float] = {}
        self._push: dict[str, bool] = {}
        self._pos: dict[str, int] = {}
        self._pred: dict[str, Optional[int]] = {}
        self._int_ms: dict[str, Optional[int]] = {}
        self._part: Optional[int] = None
        self._remaining_s: Optional[float] = None
        self._started = False
        self._finished: dict[str, bool] = {}
        self._last: Optional[list] = None
        self._change_since: Optional[float] = None

    def subscribe(self) -> None:
        self._bus.on("standings", self._on_standings)
        self._bus.on("qualifyingPart", self._on_part)
        self._bus.on("sessionInfo", self._on_session_info)
        self._bus.on("ExtrapolatedClock", self._on_clock)
        self._bus.on("driverLapClassification:*", self._on_classification, priority=1)
        self._bus.on("lapPrediction:*", self._on_prediction, priority=1)
        self._bus.on("driverInt:*", self._on_interval, priority=1)
        self._bus.on("driverStatus:*", self._on_status, priority=1)
        self._bus.on("livePosition:*", self._on_position, priority=1)

    def _on_session_info(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and data.get("sessionStatus") == "Started" and not self._started:
            self._started = True
            self._recompute(clock_time)

    def _on_classification(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and data.get("type") is not None:
            self._push[num] = data.get("type") in ("PUSH", "WET")
            self._recompute(clock_time)

    def _on_prediction(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict):
            self._pred[num] = data.get("predictedPos")
            self._recompute(clock_time)

    def _on_interval(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict):
            self._int_ms[num] = _int_ms(data.get("interval"))
            self._recompute(clock_time)

    def _on_status(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, str):
            self._finished[num] = data == "CHECKERED"
            self._recompute(clock_time)

    def _on_position(self, num: str, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and isinstance(data.get("dp"), (int, float)):
            self._dp[num] = float(data["dp"])
            self._recompute(clock_time)

    def _on_standings(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        for d in data.get("drivers", []):
            if isinstance(d, dict) and "num" in d and "position" in d:
                self._pos[str(d["num"])] = d["position"]
        self._recompute(clock_time)

    def _on_part(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, int):
            self._part = data
            self._recompute(clock_time)

    def _on_clock(self, data: Any, clock_time: datetime) -> None:
        if isinstance(data, dict) and "Remaining" in data:
            self._remaining_s = _remaining_s(data.get("Remaining"))
            self._recompute(clock_time)

    def _at_risk_window(self) -> bool:
        """At risk window."""
        return self._remaining_s is not None and self._remaining_s < AT_RISK_WINDOW_S

    def _push_by_dp(self) -> list:
        """Push by dp."""
        candidates = [n for n in self._dp if self._push.get(n) and not self._finished.get(n)]

        def key(n: str):
            pred = self._pred.get(n)
            pred_key = pred if isinstance(pred, int) else float("inf")
            return (-self._dp[n], pred_key)

        return sorted(candidates, key=key)

    def _pick_practice(self) -> list:
        return self._push_by_dp()[:2]

    def _pick_q12(self, part: int) -> list:
        push = self._push_by_dp()
        if not self._at_risk_window():
            return push[:2]
        zone = set(range(13, 21) if part == 1 else range(7, 16))
        at_risk = [n for n in push if self._pos.get(n) in zone]
        rest = [n for n in push if self._pos.get(n) not in zone]
        return (at_risk + rest)[:2]

    def _pick_q3(self) -> list:
        if not self._at_risk_window():
            return self._push_by_dp()[:2]
        fin = self._finished
        top5 = {n for n, p in self._pos.items() if isinstance(p, int) and p <= 5 and not fin.get(n)}
        top5 |= {n for n, p in self._pred.items() if isinstance(p, int) and p <= 5 and not fin.get(n)}
        by_dp = lambda ns: sorted(ns, key=lambda n: self._dp.get(n, -1.0), reverse=True)
        prime = by_dp([n for n in sorted(top5) if n in self._dp])
        rest = by_dp([n for n in self._dp if n not in top5 and not fin.get(n)])
        return (prime + rest)[:2]

    def _pick_race(self) -> list:
        by_pos = {p: n for n, p in self._pos.items()
                  if isinstance(p, int) and not self._finished.get(n)}
        if not by_pos:
            return []
        maxp = max(by_pos)

        def pairs(threshold_ms: int) -> list:
            out = []
            for p in range(1, maxp):
                front, behind = by_pos.get(p), by_pos.get(p + 1)
                if front is None or behind is None:
                    continue
                iv = self._int_ms.get(behind)
                if iv is not None and iv < threshold_ms:
                    out.append((p, front, behind))
            return out

        chosen = pairs(500) or pairs(1000)
        if chosen:
            chosen.sort(key=lambda x: x[0])
            return [chosen[0][1], chosen[0][2]]
        return [by_pos[p] for p in sorted(by_pos)[:2]]

    def _recompute(self, clock_time: datetime) -> None:
        if not self._started:
            return
        st = self._st
        if st == "practice":
            pair = self._pick_practice()
        elif st == "qualifying":
            pair = self._pick_q3() if (self._part or 1) >= 3 else self._pick_q12(self._part or 1)
        elif st in ("race", "sprint"):
            pair = self._pick_race()
        else:
            pair = []
        pair = pair[:2]
        now_ms = clock_time.timestamp() * 1000.0
        if pair == self._last:
            self._change_since = None
            return
        if not self._last:
            self._last = list(pair)
            self._change_since = None
            self._bus.emit("dashAutoSelect", list(pair), clock_time)
            return
        if self._change_since is None:
            self._change_since = now_ms
        elif now_ms - self._change_since >= HOLD_MS:
            self._last = list(pair)
            self._change_since = None
            self._bus.emit("dashAutoSelect", list(pair), clock_time)
