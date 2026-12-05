"""Settings save."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import settings as settings_store


class SettingsSave(unittest.IsolatedAsyncioTestCase):
    def test_write_failure_propagates(self):
        fake_file = mock.MagicMock()
        fake_file.read_text.side_effect = FileNotFoundError()
        fake_file.write_text.side_effect = OSError("No space left on device")
        with mock.patch.object(settings_store, "SETTINGS_FILE", fake_file), \
             mock.patch.object(settings_store, "DATA_HOME", mock.MagicMock()), \
             mock.patch.object(settings_store, "_cache", None):
            with self.assertRaises(OSError):
                settings_store.save({"ntfy": {"topic": "spa-fp3"}})
            self.assertNotEqual(
                settings_store.get("ntfy.topic"), "spa-fp3",
                "cache must not reflect an unpersisted change",
            )

    async def test_cache_location_reports_500_when_pointer_save_fails(self):
        from fastapi import HTTPException
        from app import config
        from app.routers.settings import set_cache_location

        with tempfile.TemporaryDirectory() as old_d, tempfile.TemporaryDirectory() as new_d:
            with mock.patch.object(config, "CACHE_DIR", Path(old_d)), \
                 mock.patch.object(settings_store, "save",
                                   side_effect=OSError("No space left on device")):
                with self.assertRaises(HTTPException) as ctx:
                    await set_cache_location({"path": new_d, "move": False})
                self.assertEqual(ctx.exception.status_code, 500)

    def test_successful_save_persists_and_returns(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            sfile = home / "settings.json"
            with mock.patch.object(settings_store, "SETTINGS_FILE", sfile), \
                 mock.patch.object(settings_store, "DATA_HOME", home), \
                 mock.patch.object(settings_store, "_cache", None):
                out = settings_store.save({"ntfy": {"topic": "spa-fp3"}})
                self.assertEqual(out["ntfy"]["topic"], "spa-fp3")
                on_disk = json.loads(sfile.read_text())
                self.assertEqual(on_disk["ntfy"]["topic"], "spa-fp3")


if __name__ == "__main__":
    unittest.main()
