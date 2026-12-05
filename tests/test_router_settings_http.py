import unittest
from unittest import mock
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
import app.routers.settings as settings_router


class GetSettingsEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_get_settings_includes_resolved_cache_paths(self):
        with mock.patch.object(settings_router.settings_store, "load",
                                return_value={"ntfy": {"topic": "spa-fp3"}}), \
             mock.patch.object(settings_router.config, "CACHE_DIR", Path("/tmp/cache")), \
             mock.patch.object(settings_router.settings_store, "DATA_HOME", Path("/tmp/home")), \
             mock.patch.object(settings_router.settings_store, "instance_port", return_value=1950):
            r = self.client.get("/api/v1/settings")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["ntfy"]["topic"], "spa-fp3")
        self.assertEqual(body["_cacheDir"], "/tmp/cache")
        self.assertEqual(body["_dataHome"], "/tmp/home")
        self.assertEqual(body["_port"], 1950)

    def test_get_settings_port_reflects_instance_port_not_settings_json(self):
        with mock.patch.object(settings_router.settings_store, "load",
                                return_value={}), \
             mock.patch.object(settings_router.settings_store, "instance_port",
                                return_value=1988) as m:
            r = self.client.get("/api/v1/settings")
        self.assertEqual(r.json()["_port"], 1988)
        m.assert_called_once_with()

    def test_get_settings_has_no_rainbow_key_fields(self):
        with mock.patch.object(settings_router.settings_store, "load", return_value={"debug": True}):
            body = self.client.get("/api/v1/settings").json()
        self.assertNotIn("rainbowAiApiKey", body)
        self.assertNotIn("rainbowAiApiKeySet", body)


class UpdateSettingsEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_update_settings_persists_and_returns_merged(self):
        with mock.patch.object(settings_router.settings_store, "save",
                                return_value={"ntfy": {"repeat": True}}) as m:
            r = self.client.put("/api/v1/settings", json={"ntfy": {"repeat": True}})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["ntfy"]["repeat"], True)
        m.assert_called_once_with({"ntfy": {"repeat": True}})

    def test_update_settings_strips_cache_dir_before_saving(self):
        with mock.patch.object(settings_router.settings_store, "save",
                                return_value={}) as m:
            self.client.put("/api/v1/settings", json={"cacheDir": "/evil/path", "ntfy": {}})
        m.assert_called_once_with({"ntfy": {}})

    def test_update_settings_strips_port_before_saving(self):
        with mock.patch.object(settings_router.settings_store, "save",
                                return_value={}) as m:
            self.client.put("/api/v1/settings", json={"_port": 9999, "ntfy": {}})
        m.assert_called_once_with({"ntfy": {}})

    def test_update_settings_rejects_non_object_body(self):
        r = self.client.put("/api/v1/settings", json=["not", "an", "object"])
        self.assertEqual(r.status_code, 422)

    def test_update_settings_persist_failure_is_500(self):
        with mock.patch.object(settings_router.settings_store, "save",
                                side_effect=OSError("No space left on device")):
            r = self.client.put("/api/v1/settings", json={"debug": True})
        self.assertEqual(r.status_code, 500)


class CacheLocationEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_missing_path_is_400(self):
        r = self.client.post("/api/v1/settings/cache-location", json={"move": False})
        self.assertEqual(r.status_code, 400)

    def test_blank_path_is_400(self):
        r = self.client.post("/api/v1/settings/cache-location", json={"path": "   "})
        self.assertEqual(r.status_code, 400)

    def test_overlapping_target_is_rejected(self):
        with mock.patch.object(settings_router.config, "CACHE_DIR", Path("/tmp/cache")):
            r = self.client.post(
                "/api/v1/settings/cache-location",
                json={"path": "/tmp/cache/nested", "move": False},
            )
        self.assertEqual(r.status_code, 400)
        self.assertIn("overlap", r.json()["detail"])

    def test_successful_pointer_update_without_move(self):
        with mock.patch.object(settings_router.config, "CACHE_DIR", Path("/tmp/old-cache")), \
             mock.patch.object(settings_router.settings_store, "save", return_value={}) as m:
            r = self.client.post(
                "/api/v1/settings/cache-location",
                json={"path": "/tmp/new-cache", "move": False},
            )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["cacheDir"], "/tmp/new-cache")
        self.assertTrue(body["restartRequired"])
        m.assert_called_once_with({"cacheDir": "/tmp/new-cache"})


if __name__ == "__main__":
    unittest.main()


class ServerManagedFields(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_set_flag_in_put_body_is_refused(self):
        with mock.patch.object(settings_router.settings_store, "save",
                                return_value={}) as m:
            r = self.client.put("/api/v1/settings", json={"rainbowAiApiKeySet": False, "debug": True})
        self.assertEqual(r.status_code, 400)
        m.assert_not_called()

    def test_put_response_is_the_saved_settings_unmodified(self):
        with mock.patch.object(settings_router.settings_store, "save",
                                return_value={"debug": True}):
            body = self.client.put("/api/v1/settings", json={"debug": True}).json()
        self.assertEqual(body, {"debug": True, "_restartRequired": []})
