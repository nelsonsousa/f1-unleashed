import unittest
from unittest import mock
from datetime import datetime, timezone

import pandas as pd
from fastapi.testclient import TestClient

from app.main import app
import app.routers.races as races_router


def _schedule_df():
    return pd.DataFrame([{
        "RoundNumber": 1,
        "EventName": "Bahrain Grand Prix",
        "Country": "Bahrain",
        "Location": "Sakhir",
        "EventDate": "2026-03-08",
        "EventFormat": "conventional",
        "Session1": "Practice 1", "Session1DateUtc": "2026-03-06T11:30:00",
        "Session2": "Practice 2", "Session2DateUtc": "2026-03-06T15:00:00",
        "Session3": None, "Session3DateUtc": None,
        "Session4": None, "Session4DateUtc": None,
        "Session5": "Race", "Session5DateUtc": "2099-03-08T15:00:00",
    }])


class YearsEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_years_reflects_calendar_store_data(self):
        with mock.patch.object(races_router, "get_available_years", return_value=[2027, 2026]):
            r = self.client.get("/api/v1/years")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["years"], [2027, 2026])


class ScheduleEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_schedule_shapes_events_and_sessions(self):
        with mock.patch.object(races_router, "get_event_schedule", return_value=_schedule_df()):
            r = self.client.get("/api/v1/schedule/2026")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["year"], 2026)
        self.assertEqual(len(body["events"]), 1)
        event = body["events"][0]
        self.assertEqual(event["name"], "Bahrain Grand Prix")
        session_names = [s["name"] for s in event["sessions"]]
        self.assertEqual(session_names, ["Practice 1", "Practice 2", "Race"])

    def test_schedule_upstream_failure_is_500(self):
        with mock.patch.object(races_router, "get_event_schedule", side_effect=RuntimeError("fastf1 down")):
            r = self.client.get("/api/v1/schedule/2026")
        self.assertEqual(r.status_code, 500)


class NextSessionEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_returns_next_upcoming_session(self):
        with mock.patch.object(races_router, "get_event_schedule", return_value=_schedule_df()):
            r = self.client.get("/api/v1/schedule/next-session")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["event_name"], "Bahrain Grand Prix")
        self.assertEqual(body["session_type"], "Race")

    def test_no_upcoming_sessions_is_404(self):
        empty = pd.DataFrame(columns=_schedule_df().columns)
        with mock.patch.object(races_router, "get_event_schedule", return_value=empty):
            r = self.client.get("/api/v1/schedule/next-session")
        self.assertEqual(r.status_code, 404)


class RefreshYearEndpoint(unittest.TestCase):
    """Refresh year endpoint."""

    def setUp(self):
        self.client = TestClient(app)

    def test_refresh_triggers_refresh_store_and_reports_changed_keys(self):
        with mock.patch.object(
            races_router, "refresh_store",
            return_value=({"events": []}, {"Bahrain Grand Prix"}),
        ) as refresh_mock:
            r = self.client.get("/api/v1/refresh/2026")

        refresh_mock.assert_called_once_with(2026)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["year"], 2026)
        self.assertTrue(body["success"])
        self.assertEqual(body["changed"], ["Bahrain Grand Prix"])

    def test_refresh_upstream_failure_maps_to_502(self):
        with mock.patch.object(
            races_router, "refresh_store", side_effect=RuntimeError("ICS feed unreachable"),
        ):
            r = self.client.get("/api/v1/refresh/2026")
        self.assertEqual(r.status_code, 502)


class RouterSurface(unittest.TestCase):
    """Router surface."""

    def test_only_the_expected_routes_exist(self):
        paths = {route.path for route in races_router.router.routes}
        self.assertEqual(
            paths,
            {
                "/schedule/next-session",
                "/schedule/live-capture",
                "/schedule/check-now",
                "/schedule/connection-status",
                "/years",
                "/schedule/{year}",
                "/refresh/{year}",
            },
        )


if __name__ == "__main__":
    unittest.main()
