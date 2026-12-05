import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import settings as settings_store
from app.services import team_radio

LOCAL_BASE = "http://127.0.0.1:18765"
SESSION_PATH = "2026/2026-10-18_Test_Grand_Prix/2026-10-18_Race/"
CAPTURES = [
    {"Path": "TeamRadio/VER_1.mp3"},
    {"Path": "TeamRadio/HAM_2.mp3"},
]


class _FakeResponse:
    status = 200

    async def read(self):
        return b"audio"

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _RecordingSession:
    def __init__(self):
        self.urls = []

    def get(self, url, *args, **kwargs):
        self.urls.append(url)
        return _FakeResponse()


class _SettingsCase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.sfile = self.home / "settings.json"
        for p in (
            mock.patch.object(settings_store, "SETTINGS_FILE", self.sfile),
            mock.patch.object(settings_store, "DATA_HOME", self.home),
            mock.patch.object(settings_store, "_cache", None),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _override(self, endpoints):
        self.sfile.write_text(json.dumps({"endpoints": endpoints}))
        settings_store._cache = None

    def _download(self):
        session = _RecordingSession()
        cache = self.home / "cache"
        count = asyncio.run(
            team_radio.download_captures(cache, SESSION_PATH, CAPTURES, session=session)
        )
        return session.urls, count


class OverrideHonoured(_SettingsCase):

    def test_clip_url_starts_with_overridden_base_and_static_path(self):
        self._override({"f1LivetimingBase": LOCAL_BASE})
        url = team_radio.clip_url(SESSION_PATH, "TeamRadio/VER_1.mp3")
        self.assertEqual(url, f"{LOCAL_BASE}/static/{SESSION_PATH}TeamRadio/VER_1.mp3")

    def test_clip_url_follows_overridden_static_path(self):
        self._override({"f1LivetimingBase": LOCAL_BASE, "f1LivetimingStaticPath": "/mirror"})
        url = team_radio.clip_url(SESSION_PATH, "TeamRadio/VER_1.mp3")
        self.assertEqual(url, f"{LOCAL_BASE}/mirror/{SESSION_PATH}TeamRadio/VER_1.mp3")

    def test_every_downloaded_clip_url_starts_with_overridden_base(self):
        self._override({"f1LivetimingBase": LOCAL_BASE})
        urls, count = self._download()
        self.assertEqual(count, len(CAPTURES))
        self.assertEqual(len(urls), len(CAPTURES))
        for url in urls:
            self.assertTrue(
                url.startswith(f"{LOCAL_BASE}/static/"),
                f"clip fetched from {url}, expected prefix {LOCAL_BASE}/static/",
            )
        self.assertEqual(
            sorted(urls),
            sorted(f"{LOCAL_BASE}/static/{SESSION_PATH}{c['Path']}" for c in CAPTURES),
        )

    def test_no_clip_url_points_at_real_cdn_when_overridden(self):
        self._override({"f1LivetimingBase": LOCAL_BASE})
        urls, _ = self._download()
        for url in urls:
            self.assertNotIn("livetiming.formula1.com", url)


class DefaultUnchanged(_SettingsCase):

    def test_clip_url_default_is_real_cdn_without_override(self):
        url = team_radio.clip_url(SESSION_PATH, "TeamRadio/VER_1.mp3")
        self.assertEqual(
            url,
            f"https://livetiming.formula1.com/static/{SESSION_PATH}TeamRadio/VER_1.mp3",
        )

    def test_downloaded_clip_urls_default_to_real_cdn_without_override(self):
        urls, count = self._download()
        self.assertEqual(count, len(CAPTURES))
        self.assertEqual(
            sorted(urls),
            sorted(
                f"https://livetiming.formula1.com/static/{SESSION_PATH}{c['Path']}"
                for c in CAPTURES
            ),
        )

    def test_slash_handling_unchanged_for_odd_static_path_and_capture(self):
        url = team_radio.clip_url("/" + SESSION_PATH.rstrip("/") + "/", "/TeamRadio/VER_1.mp3")
        self.assertEqual(
            url,
            f"https://livetiming.formula1.com/static/{SESSION_PATH}TeamRadio/VER_1.mp3",
        )


if __name__ == "__main__":
    unittest.main()
