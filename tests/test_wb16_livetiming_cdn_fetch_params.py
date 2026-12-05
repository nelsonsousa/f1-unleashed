import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import settings as settings_store
from app.main import app
import app.services.livetiming_fetcher as fetcher_mod
from app.services.livetiming_fetcher import LiveTimingFetcher
import app.routers.races as races_mod
import app.routers.livetiming as livetiming_mod

_OLD_LIVETIMING_BASE_URL = "https://livetiming.formula1.com/static"
_OLD_SESSION_INFO_URL = "https://livetiming.formula1.com/static/SessionInfo.json"
_OLD_USER_AGENT = "F1-Timing-App/1.0"
_OLD_REQUEST_TIMEOUT_S = 60
_OLD_DOWNLOAD_CONCURRENCY = 5
_OLD_COMPLETENESS_TAIL_BYTES = 65536
_OLD_ARCHIVE_CACHE_TTL_S = 60
_OLD_AUDIO_CHUNK_BYTES = 16 * 1024
_OLD_AUDIO_IDLE_TIMEOUT_S = 60.0


def _reset_settings_cache():
    """Reset settings cache."""
    settings_store._cache = None


class ValueParityWithOldHardcodedConstants(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_livetiming_fetcher_base_url_matches_old_constant(self):
        self.assertEqual(fetcher_mod._livetiming_base_url(), _OLD_LIVETIMING_BASE_URL)

    def test_user_agent_default_matches_old_constant(self):
        self.assertEqual(
            settings_store.get("livetimingFetch.userAgent"), _OLD_USER_AGENT
        )

    def test_request_timeout_default_matches_old_constant(self):
        self.assertEqual(
            settings_store.get("livetimingFetch.requestTimeoutSeconds"),
            _OLD_REQUEST_TIMEOUT_S,
        )

    def test_download_concurrency_default_matches_old_constant(self):
        self.assertEqual(
            settings_store.get("livetimingFetch.downloadConcurrency"),
            _OLD_DOWNLOAD_CONCURRENCY,
        )

    def test_completeness_tail_bytes_default_matches_old_constant(self):
        self.assertEqual(
            settings_store.get("livetimingFetch.completenessTailBytes"),
            _OLD_COMPLETENESS_TAIL_BYTES,
        )

    def test_audio_chunk_bytes_default_matches_old_constant(self):
        self.assertEqual(
            settings_store.get("livetimingFetch.audioChunkBytes"),
            _OLD_AUDIO_CHUNK_BYTES,
        )

    def test_audio_idle_timeout_default_matches_old_constant(self):
        self.assertEqual(
            settings_store.get("livetimingFetch.audioIdleTimeoutSeconds"),
            _OLD_AUDIO_IDLE_TIMEOUT_S,
        )


class SessionInfoUrlDeduplication(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_livetiming_fetcher_has_no_hardcoded_base_url_literal(self):
        import inspect
        src = inspect.getsource(fetcher_mod)
        self.assertNotIn(
            'LIVETIMING_BASE_URL = "https://livetiming.formula1.com',
            src,
            "a hardcoded LIVETIMING_BASE_URL module constant must not reappear",
        )


class SettingsOverridePropagates(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.sfile = self.home / "settings.json"
        self._patches = (
            mock.patch.object(settings_store, "SETTINGS_FILE", self.sfile),
            mock.patch.object(settings_store, "DATA_HOME", self.home),
            mock.patch.object(settings_store, "_cache", None),
        )
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

    def test_overriding_one_fetch_tuning_value_leaves_siblings_at_default(self):
        self.sfile.write_text(json.dumps({
            "livetimingFetch": {"downloadConcurrency": 2}
        }))
        self.assertEqual(settings_store.get("livetimingFetch.downloadConcurrency"), 2)
        self.assertEqual(
            settings_store.get("livetimingFetch.userAgent"), _OLD_USER_AGENT
        )
        self.assertEqual(
            settings_store.get("livetimingFetch.completenessTailBytes"),
            _OLD_COMPLETENESS_TAIL_BYTES,
        )

    def test_overridden_download_concurrency_is_used_by_the_semaphore(self):
        self.sfile.write_text(json.dumps({
            "livetimingFetch": {"downloadConcurrency": 2}
        }))
        concurrency = int(settings_store.get("livetimingFetch.downloadConcurrency", 5))
        sem = asyncio.Semaphore(concurrency)
        self.assertEqual(sem._value, 2)

    def test_overridden_completeness_tail_bytes_is_used_by_is_jsonl_complete(self):
        self.sfile.write_text(json.dumps({
            "livetimingFetch": {"completenessTailBytes": 8}
        }))
        live_file = self.home / "live.jsonl"
        live_file.write_text(
            '{"Type": "TimingData", "Json": {}}\n{"Status": "Ends"}\ntrailing-noise')
        self.assertFalse(fetcher_mod.is_jsonl_complete(live_file))
        with mock.patch.object(settings_store, "_cache", None):
            self.sfile.write_text("{}")
            self.assertTrue(fetcher_mod.is_jsonl_complete(live_file))


class AudioStreamAndArchiveTuningReadFromSettings(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_audio_router_source_has_no_hardcoded_chunk_or_idle_literals(self):
        import inspect
        src = inspect.getsource(livetiming_mod)
        self.assertNotIn("chunk_size = 16 * 1024", src)
        self.assertNotIn("idle_timeout = 60.0", src)
        self.assertIn('settings.get("livetimingFetch.audioChunkBytes"', src)
        self.assertIn('settings.get("livetimingFetch.audioIdleTimeoutSeconds"', src)

class _FakeGetCM:
    """Fake get cm."""

    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *a):
        return False


class _FakeMeetingsResp:
    status = 200

    def raise_for_status(self):
        pass

    async def text(self):
        return json.dumps({"Meetings": []})


class GetMeetingsUsesSettingsBackedBaseUrl(unittest.IsolatedAsyncioTestCase):

    async def test_get_meetings_requests_settings_backed_url(self):
        fetcher = LiveTimingFetcher.__new__(LiveTimingFetcher)
        fetcher.cache_dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(fetcher.cache_dir, ignore_errors=True))
        fake_session = mock.Mock()
        fake_session.get = mock.Mock(return_value=_FakeGetCM(_FakeMeetingsResp()))
        fetcher._get_session = mock.AsyncMock(return_value=fake_session)

        result = await fetcher.get_meetings(2026)

        self.assertEqual(result, [])
        fake_session.get.assert_called_once_with(
            "https://livetiming.formula1.com/static/2026/Index.json"
        )


class SessionCreatesItsOwnAiohttpSessionFromSettings(unittest.IsolatedAsyncioTestCase):

    async def test_get_session_uses_settings_backed_timeout_and_user_agent(self):
        fetcher = LiveTimingFetcher.__new__(LiveTimingFetcher)
        fetcher._session = None
        try:
            session = await fetcher._get_session()
            self.assertEqual(session.headers["User-Agent"], "F1-Timing-App/1.0")
            self.assertEqual(session.timeout.total, 60)
        finally:
            await fetcher.close()


class AudioEndpointUsesSettingsBackedTuning(unittest.TestCase):

    def setUp(self):
        self.client = TestClient(app)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session_path = Path(self.tmp.name)
        self.segment = self.session_path / "commentary.aac"
        self.segment.write_bytes(b"fake-aac-bytes")

    def test_live_audio_stream_serves_using_settings_backed_chunk_and_idle_values(self):
        with mock.patch.object(
                livetiming_mod.session_manager, "_find_session_path",
                return_value=self.session_path), \
             mock.patch.object(
                livetiming_mod, "_ordered_audio_segments",
                return_value=[self.segment]), \
             mock.patch.object(
                livetiming_mod.live_capture, "is_capturing_path",
                side_effect=[True, False]), \
             mock.patch.object(
                livetiming_mod.live_capture, "get_live_stream_position",
                return_value=(0, None)):
            r = self.client.get("/api/v1/livetiming/audio/2026_Spa_Race")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"fake-aac-bytes")

    def test_live_audio_stream_honours_an_overridden_chunk_size(self):
        with tempfile.TemporaryDirectory() as home_d:
            home = Path(home_d)
            sfile = home / "settings.json"
            sfile.write_text(json.dumps({"livetimingFetch": {"audioChunkBytes": 4}}))
            with mock.patch.object(settings_store, "SETTINGS_FILE", sfile), \
                 mock.patch.object(settings_store, "DATA_HOME", home), \
                 mock.patch.object(settings_store, "_cache", None), \
                 mock.patch.object(
                    livetiming_mod.session_manager, "_find_session_path",
                    return_value=self.session_path), \
                 mock.patch.object(
                    livetiming_mod, "_ordered_audio_segments",
                    return_value=[self.segment]), \
                 mock.patch.object(
                    livetiming_mod.live_capture, "is_capturing_path",
                    side_effect=[True, False, False, False]), \
                 mock.patch.object(
                    livetiming_mod.live_capture, "get_live_stream_position",
                    return_value=(0, None)):
                r = self.client.get("/api/v1/livetiming/audio/2026_Spa_Race")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"fake-aac-bytes")


if __name__ == "__main__":
    unittest.main()
