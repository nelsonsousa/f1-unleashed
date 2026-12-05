"""Wb9 championship processor."""
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from app import config, settings
from app.processing.message_bus import SessionMessageBus
from app.processing.processors.championship_processor import ChampionshipProcessor
from app.processing.processors.driver_list_processor import DriverListProcessor


class ChampionshipProcessorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        for patcher in (
            mock.patch.object(settings, "DATA_HOME", Path(self._tmp.name)),
            mock.patch.object(config, "CACHE_DIR", Path(self._tmp.name) / "cache"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _make(self, session_type="race", year=None):
        bus = SessionMessageBus()
        kwargs = {} if year is None else {"year": year}
        proc = ChampionshipProcessor(bus, session_type, **kwargs)
        proc.subscribe()
        drivers = []
        constructors = []
        bus.on("championshipDrivers", lambda d, ct: drivers.append(d))
        bus.on("championshipConstructors", lambda d, ct: constructors.append(d))
        return bus, drivers, constructors

    def _ct(self):
        return datetime(2026, 7, 18, 10, 0, tzinfo=timezone.utc)

    def test_inactive_outside_race_and_sprint_never_subscribes(self):
        bus, drivers, constructors = self._make(session_type="Qualifying")
        bus.emit("ChampionshipPrediction", {
            "Drivers": {"44": {"CurrentPosition": 2, "PredictedPosition": 1,
                                "CurrentPoints": 100, "PredictedPoints": 125}},
        }, self._ct())
        self.assertEqual(drivers, [])
        self.assertEqual(constructors, [])

    def test_active_for_race_lowercase_session_type(self):
        bus, drivers, _ = self._make(session_type="race")
        bus.emit("ChampionshipPrediction", {
            "Drivers": {"44": {"CurrentPosition": 2, "PredictedPosition": 1,
                                "CurrentPoints": 100, "PredictedPoints": 125}},
        }, self._ct())
        self.assertEqual(len(drivers), 1)

    def test_active_for_sprint(self):
        bus, drivers, _ = self._make(session_type="sprint")
        bus.emit("ChampionshipPrediction", {
            "Drivers": {"44": {"CurrentPosition": 2, "PredictedPosition": 1,
                                "CurrentPoints": 100, "PredictedPoints": 125}},
        }, self._ct())
        self.assertEqual(len(drivers), 1)

    def test_points_and_positions_gained_computed_from_prediction(self):
        bus, drivers, _ = self._make()
        bus.emit("ChampionshipPrediction", {
            "Drivers": {"44": {"CurrentPosition": 3, "PredictedPosition": 1,
                                "CurrentPoints": 100, "PredictedPoints": 125}},
        }, self._ct())
        d = drivers[-1][0]
        self.assertEqual(d["driverNumber"], "44")
        self.assertEqual(d["predictedPosition"], 1)
        self.assertEqual(d["predictedPoints"], 125)
        self.assertEqual(d["pointsGained"], 25)
        self.assertEqual(d["positionsGained"], 2)

    def test_drivers_sorted_by_predicted_position_nones_last(self):
        bus, drivers, _ = self._make()
        bus.emit("ChampionshipPrediction", {
            "Drivers": {
                "44": {"PredictedPosition": 3},
                "1": {"PredictedPosition": 1},
                "16": {},
            },
        }, self._ct())
        order = [d["driverNumber"] for d in drivers[-1]]
        self.assertEqual(order, ["1", "44", "16"])

    def test_driver_list_arrival_fills_name_and_colour_and_reemits(self):
        bus, drivers, _ = self._make()
        bus.emit("ChampionshipPrediction", {
            "Drivers": {"44": {"CurrentPosition": 2, "PredictedPosition": 1,
                                "CurrentPoints": 100, "PredictedPoints": 110}},
        }, self._ct())
        self.assertEqual(len(drivers), 1)
        self.assertIsNone(drivers[-1][0]["teamColour"])
        self.assertEqual(drivers[-1][0]["driverName"], "44")

        bus.emit("driverList", {
            "44": {"lastName": "Hamilton", "color": "#27F4D2", "teamName": "Mercedes"},
        }, self._ct())
        self.assertEqual(len(drivers), 2, "driverList arrival must re-emit")
        self.assertEqual(drivers[-1][0]["driverName"], "Hamilton")
        self.assertEqual(drivers[-1][0]["teamColour"], "#27F4D2")

    def test_driver_list_before_any_prediction_does_not_emit(self):
        bus, drivers, _ = self._make()
        bus.emit("driverList", {
            "44": {"lastName": "Hamilton", "color": "#27F4D2", "teamName": "Mercedes"},
        }, self._ct())
        self.assertEqual(drivers, [])

    def test_constructors_sticky_team_name_only_carried_once(self):
        bus, _, constructors = self._make()
        bus.emit("ChampionshipPrediction", {
            "Teams": {
                "McLaren Mercedes": {"TeamName": "McLaren", "CurrentPosition": 1,
                                      "PredictedPosition": 1, "CurrentPoints": 400,
                                      "PredictedPoints": 420},
            },
        }, self._ct())
        self.assertEqual(constructors[-1][0]["teamName"], "McLaren")

        bus.emit("ChampionshipPrediction", {
            "Teams": {"McLaren Mercedes": {"PredictedPoints": 425}},
        }, self._ct())
        self.assertEqual(len(constructors[-1]), 1)
        self.assertEqual(constructors[-1][0]["teamName"], "McLaren")
        self.assertEqual(constructors[-1][0]["predictedPoints"], 425)

    def test_unchanged_prediction_does_not_reemit(self):
        bus, drivers, _ = self._make()
        entry = {"CurrentPosition": 2, "PredictedPosition": 1,
                  "CurrentPoints": 100, "PredictedPoints": 110}
        bus.emit("ChampionshipPrediction", {"Drivers": {"44": dict(entry)}}, self._ct())
        self.assertEqual(len(drivers), 1)
        bus.emit("ChampionshipPrediction", {"Drivers": {"44": dict(entry)}}, self._ct())
        self.assertEqual(len(drivers), 1, "identical fields must not trigger a re-emit")

    def test_non_dict_payload_is_ignored(self):
        bus, drivers, constructors = self._make()
        bus.emit("ChampionshipPrediction", "oops", self._ct())
        self.assertEqual(drivers, [])
        self.assertEqual(constructors, [])

    def test_missing_points_or_position_fields_yield_none_gains(self):
        bus, drivers, _ = self._make()
        bus.emit("ChampionshipPrediction", {
            "Drivers": {"44": {"PredictedPosition": 1}},
        }, self._ct())
        d = drivers[-1][0]
        self.assertIsNone(d["pointsGained"])
        self.assertIsNone(d["positionsGained"])

    def test_driver_absent_from_session_driverlist_resolves_via_season_cache(self):
        year = 2026

        bus_a = SessionMessageBus()
        dlp_a = DriverListProcessor(bus_a, "race", year=year)
        dlp_a.subscribe()
        bus_a.emit("DriverList", {
            "6": {"Tla": "HAD", "TeamName": "Racing Bulls",
                  "TeamColour": "6C98FF", "LastName": "Hadjar"},
        }, self._ct())

        bus_b, drivers, _ = self._make(year=year)
        bus_b.emit("ChampionshipPrediction", {
            "Drivers": {"6": {"CurrentPosition": 14, "PredictedPosition": 14,
                                "CurrentPoints": 22, "PredictedPoints": 22}},
        }, self._ct())

        d = next(d for d in drivers[-1] if d["driverNumber"] == "6")
        self.assertEqual(
            d["driverName"], "Hadjar",
            "must resolve via the season cache, not fall back to the bare car number",
        )
        self.assertEqual(d["teamColour"], "#6C98FF")


if __name__ == "__main__":
    unittest.main()
