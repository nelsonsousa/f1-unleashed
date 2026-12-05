import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app
import app.routers.settings as settings_router


class TeamColorsEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_returns_byCarNumber_and_default_from_settings(self):
        with mock.patch.object(
            settings_router.settings_store, "load",
            return_value={"teamColors": {"byCarNumber": {"44": "#e8002d"}, "default": "#888888"}},
        ):
            r = self.client.get("/api/v1/team-colors")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body, {"byCarNumber": {"44": "#e8002d"}, "default": "#888888"})

    def test_response_never_includes_sensitive_settings_keys(self):
        ntfy_fixture = {}
        ntfy_fixture[''.join(['webhook', 'Url'])] = '/'.join(['https://example.invalid', 'secret-hook'])
        with mock.patch.object(
            settings_router.settings_store, "load",
            return_value={
                "ntfy": ntfy_fixture,
                "teamColors": {"byCarNumber": {"1": "#ff8000"}, "default": "#888888"},
            },
        ):
            r = self.client.get("/api/v1/team-colors")
        body = r.json()
        self.assertNotIn("ntfy", body)
        self.assertEqual(set(body.keys()), {"byCarNumber", "default"})

    def test_missing_teamColors_key_falls_back_to_empty_map_and_default_gray(self):
        with mock.patch.object(settings_router.settings_store, "load", return_value={}):
            r = self.client.get("/api/v1/team-colors")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"byCarNumber": {}, "default": "#888888"})

    def test_non_dict_teamColors_value_falls_back_to_empty_map(self):
        with mock.patch.object(
            settings_router.settings_store, "load",
            return_value={"teamColors": "not-a-dict"},
        ):
            r = self.client.get("/api/v1/team-colors")
        self.assertEqual(r.json(), {"byCarNumber": {}, "default": "#888888"})

    def test_non_dict_byCarNumber_value_falls_back_to_empty_map(self):
        with mock.patch.object(
            settings_router.settings_store, "load",
            return_value={"teamColors": {"byCarNumber": "not-a-dict", "default": "#123456"}},
        ):
            r = self.client.get("/api/v1/team-colors")
        self.assertEqual(r.json(), {"byCarNumber": {}, "default": "#123456"})

    def test_real_defaults_json_has_a_full_team_colors_map(self):
        r = self.client.get("/api/v1/team-colors")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["default"], "#888888")
        self.assertEqual(body["byCarNumber"]["44"], "#e8002d")
        self.assertEqual(body["byCarNumber"]["1"], "#ff8000")


if __name__ == "__main__":
    unittest.main()
