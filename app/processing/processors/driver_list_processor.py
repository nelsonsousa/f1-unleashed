"""Driver list processor."""

from datetime import datetime
from typing import Any, Optional

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.base import Processor
from app.processing.timing.standings import get_team_colors, get_default_car_color
from app.services import season_entry_cache


class DriverListProcessor(Processor):
    def __init__(self, bus: SessionMessageBus, session_type: str, year: Optional[int] = None):
        super().__init__(bus, session_type)
        self._drivers: dict[str, dict] = {}
        self._initialized = False
        self._year = year

    def subscribe(self) -> None:
        self._bus.on("DriverList", self._handle)

    def _handle(self, data: Any, clock_time: datetime) -> None:
        if not isinstance(data, dict):
            return

        info_changed = False
        for num, info in data.items():
            if not isinstance(info, dict):
                continue
            existing = self._drivers.get(num)
            if existing is None:
                existing = {"tla": "", "teamName": "", "teamColour": "", "lastName": ""}
                self._drivers[num] = existing
                info_changed = True
            for src, dst in (("Tla", "tla"),
                             ("TeamName", "teamName"),
                             ("TeamColour", "teamColour"),
                             ("LastName", "lastName")):
                v = info.get(src)
                if v and existing.get(dst) != v:
                    existing[dst] = v
                    info_changed = True

        if not self._initialized:
            self._initialized = True
            info_changed = True

        if info_changed:
            team_colors = get_team_colors()
            default_color = get_default_car_color()
            payload = {
                num: {**d, "color": (f"#{d['teamColour']}" if d.get("teamColour")
                                     else team_colors.get(num, default_color))}
                for num, d in self._drivers.items()
            }
            if self._year is not None:
                for num, d in payload.items():
                    season_entry_cache.update_driver(self._year, num, {
                        "tla": d.get("tla"),
                        "name": d.get("lastName"),
                        "team": d.get("teamName"),
                        "colour": d.get("color"),
                        "number": num,
                    })
                    if d.get("teamName"):
                        season_entry_cache.update_team(self._year, d["teamName"], {
                            "name": d["teamName"],
                            "colour": d.get("color"),
                        })
            self._bus.emit("driverList", payload, clock_time)
