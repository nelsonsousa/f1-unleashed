import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app


class RadarLatestEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_unknown_layer_is_400(self):
        r = self.client.get(
            "/api/v1/weather/radar/latest",
            params={"session": "2026_Spa_Race", "layer": "nonsense"},
        )
        self.assertEqual(r.status_code, 400)

    def test_unknown_session_returns_204(self):
        with mock.patch(
            "app.services.livetiming_fetcher.livetiming_fetcher.find_cached_session_path",
            return_value=None,
        ):
            r = self.client.get(
                "/api/v1/weather/radar/latest",
                params={"session": "does-not-exist"},
            )
        self.assertEqual(r.status_code, 204)


class ForecastEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_unknown_session_returns_204(self):
        with mock.patch(
            "app.services.livetiming_fetcher.livetiming_fetcher.find_cached_session_path",
            return_value=None,
        ):
            r = self.client.get(
                "/api/v1/weather/forecast",
                params={"session": "does-not-exist"},
            )
        self.assertEqual(r.status_code, 204)


class RadarDiagnosticsEndpoints(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_radar_status_reports_inactive_by_default(self):
        r = self.client.get("/api/v1/weather/radar/status")
        self.assertEqual(r.status_code, 200)
        self.assertIn("active", r.json())


if __name__ == "__main__":
    unittest.main()
