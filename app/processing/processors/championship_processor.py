"""Championship processor."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor
from app.services import season_entry_cache

_FIELDS = ("CurrentPosition", "PredictedPosition", "CurrentPoints", "PredictedPoints")


class ChampionshipProcessor(Processor):

    def __init__(self, bus: SessionMessageBus, session_type: str, year: Optional[int] = None):
        super().__init__(bus, session_type)
        self._active = session_type in ("race", "sprint")
        self._drivers: dict[str, dict] = {}
        self._teams: dict[str, dict] = {}
        self._team_names: dict[str, str] = {}
        self._dl: dict[str, dict] = {}
        self._year = year

    def subscribe(self) -> None:
        if not self._active:
            return
        self._bus.on("ChampionshipPrediction", self._handle)
        self._bus.on("driverList", self._handle_driver_list)

    def _handle_driver_list(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        for num, info in data.items():
            if isinstance(info, dict):
                self._dl[num] = {
                    "name": info.get("lastName") or info.get("tla") or num,
                    "colour": info.get("color"),
                    "team": info.get("teamName"),
                }
        if self._drivers or self._teams:
            self._emit(clock_time)

    @staticmethod
    def _merge(store: dict, key: str, entry: dict) -> bool:
        cur = store.setdefault(key, {})
        changed = False
        for f in _FIELDS:
            if f in entry and cur.get(f) != entry[f]:
                cur[f] = entry[f]
                changed = True
        return changed

    def _handle(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return
        changed = False
        drivers = data.get("Drivers")
        if isinstance(drivers, dict):
            for num, entry in drivers.items():
                if isinstance(entry, dict):
                    changed |= self._merge(self._drivers, num, entry)
        teams = data.get("Teams")
        if isinstance(teams, dict):
            for tk, entry in teams.items():
                if isinstance(entry, dict):
                    changed |= self._merge(self._teams, tk, entry)
                    name = entry.get("TeamName")
                    if name and self._team_names.get(tk) != name:
                        self._team_names[tk] = name
                        changed = True
        if changed:
            self._emit(clock_time)

    @staticmethod
    def _gains(p: dict) -> tuple[Optional[float], Optional[int]]:
        pts = pos = None
        if p.get("PredictedPoints") is not None and p.get("CurrentPoints") is not None:
            pts = p["PredictedPoints"] - p["CurrentPoints"]
        if p.get("PredictedPosition") is not None and p.get("CurrentPosition") is not None:
            pos = p["CurrentPosition"] - p["PredictedPosition"]
        return pts, pos

    def _team_colour(self, team: Optional[str]) -> Optional[str]:
        for d in self._dl.values():
            if d.get("team") == team:
                return d.get("colour")
        if self._year is not None and team:
            cached_team = season_entry_cache.get_team(self._year, team)
            if cached_team and cached_team.get("colour"):
                return cached_team["colour"]
        return None

    def _resolve_driver(self, num: str) -> dict:
        dl = self._dl.get(num, {})
        if dl.get("name"):
            return dl
        if self._year is not None:
            cached = season_entry_cache.get_driver(self._year, num)
            if cached and (cached.get("name") or cached.get("tla")):
                return {
                    "name": cached.get("name") or cached.get("tla"),
                    "colour": dl.get("colour") or cached.get("colour"),
                    "team": dl.get("team") or cached.get("team"),
                }
        return dl

    def _emit(self, clock_time: datetime) -> None:
        drivers = []
        for num, p in self._drivers.items():
            pts, pos = self._gains(p)
            dl = self._resolve_driver(num)
            drivers.append({
                "driverNumber": num,
                "teamColour": dl.get("colour"),
                "driverName": dl.get("name", num),
                "predictedPosition": p.get("PredictedPosition"),
                "predictedPoints": p.get("PredictedPoints"),
                "pointsGained": pts,
                "positionsGained": pos,
            })
        drivers.sort(key=lambda d: (d["predictedPosition"] is None, d["predictedPosition"]))

        constructors = []
        for tk, p in self._teams.items():
            team = self._team_names.get(tk, tk)
            pts, pos = self._gains(p)
            constructors.append({
                "teamName": team,
                "teamColour": self._team_colour(team),
                "predictedPosition": p.get("PredictedPosition"),
                "predictedPoints": p.get("PredictedPoints"),
                "pointsGained": pts,
                "positionsGained": pos,
            })
        constructors.sort(key=lambda c: (c["predictedPosition"] is None, c["predictedPosition"]))

        self._bus.emit("championshipDrivers", drivers, clock_time)
        self._bus.emit("championshipConstructors", constructors, clock_time)
