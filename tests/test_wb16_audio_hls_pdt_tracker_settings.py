import asyncio
import inspect
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import settings as settings_store
import app.services.audio_pdt_tracker as pdt_mod
import app.services.live_capture as live_capture_mod
from app.services.live_capture import LiveCaptureService

_OLD_AUDIO_CHECK_S = 10
_OLD_AUDIO_STALE_S = 90
_OLD_AUDIO_WIND_DOWN_S = 600
_OLD_SIGNALR_STALL_S = 60
_OLD_LIVE_STREAM_REWIND_BYTES = 64 * 1024

_OLD_START_POLL_S = 1.0
_OLD_STEADY_POLL_S = 5.0
_OLD_FF_TIMEOUT_S = 20.0
_OLD_START_TIMEOUT_S = 60.0
_OLD_PLAYLIST_FAIL_TIMEOUT_S = 90
_OLD_LIVE_START_INDEX = 3
_OLD_SUB_PLAYLIST_RESOLVE_RETRIES = 6
_OLD_REQUEST_TIMEOUT_S = 5


def _reset_settings_cache():
    """Reset settings cache."""
    settings_store._cache = None


class LiveCaptureDefaultsMatchOldHardcodedConstants(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_audio_check_interval_matches_old_constant(self):
        self.assertEqual(
            live_capture_mod._live_capture_num("audioWatchdog.checkIntervalSeconds", 10),
            _OLD_AUDIO_CHECK_S,
        )

    def test_audio_stale_seconds_matches_old_constant(self):
        self.assertEqual(
            live_capture_mod._live_capture_num("audioWatchdog.staleSeconds", 90),
            _OLD_AUDIO_STALE_S,
        )

    def test_audio_wind_down_seconds_matches_old_constant(self):
        self.assertEqual(
            live_capture_mod._live_capture_num("audioWatchdog.windDownSeconds", 600),
            _OLD_AUDIO_WIND_DOWN_S,
        )

    def test_signalr_stall_seconds_matches_old_constant(self):
        self.assertEqual(
            live_capture_mod._live_capture_num("signalrWatchdog.stallSeconds", 60),
            _OLD_SIGNALR_STALL_S,
        )

    def test_live_stream_rewind_bytes_matches_old_constant(self):
        self.assertEqual(
            live_capture_mod._live_capture_num("liveStreamRewindBytes", 64 * 1024),
            _OLD_LIVE_STREAM_REWIND_BYTES,
        )

    def test_settings_defaults_json_values_match_old_constants(self):
        self.assertEqual(
            settings_store.get("liveCapture.audioWatchdog.checkIntervalSeconds"),
            _OLD_AUDIO_CHECK_S,
        )
        self.assertEqual(
            settings_store.get("liveCapture.audioWatchdog.staleSeconds"),
            _OLD_AUDIO_STALE_S,
        )
        self.assertEqual(
            settings_store.get("liveCapture.audioWatchdog.windDownSeconds"),
            _OLD_AUDIO_WIND_DOWN_S,
        )
        self.assertEqual(
            settings_store.get("liveCapture.signalrWatchdog.stallSeconds"),
            _OLD_SIGNALR_STALL_S,
        )
        self.assertEqual(
            settings_store.get("liveCapture.liveStreamRewindBytes"),
            _OLD_LIVE_STREAM_REWIND_BYTES,
        )

    def test_no_hardcoded_watchdog_class_constants_remain(self):
        src = inspect.getsource(live_capture_mod)
        for line in src.splitlines():
            stripped = line.strip()
            self.assertFalse(stripped.startswith("_AUDIO_CHECK_S ="), line)
            self.assertFalse(stripped.startswith("_AUDIO_STALE_S ="), line)
            self.assertFalse(stripped.startswith("_AUDIO_WIND_DOWN_S ="), line)
            self.assertFalse(stripped.startswith("_SIGNALR_STALL_S ="), line)

    def test_get_live_stream_position_default_parameter_is_no_longer_hardcoded(self):
        sig = inspect.signature(LiveCaptureService.get_live_stream_position)
        self.assertIsNone(sig.parameters["rewind_bytes"].default)


class LiveCaptureFallbackSafety(unittest.TestCase):

    def test_missing_key_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value=None):
            self.assertEqual(
                live_capture_mod._live_capture_num("audioWatchdog.staleSeconds", 90), 90
            )

    def test_non_numeric_value_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value="not-a-number"):
            self.assertEqual(
                live_capture_mod._live_capture_num("audioWatchdog.staleSeconds", 90), 90
            )

    def test_none_value_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value=None):
            self.assertEqual(
                live_capture_mod._live_capture_num("signalrWatchdog.stallSeconds", 60), 60
            )

    def test_valid_override_is_coerced_to_default_type(self):
        with mock.patch.object(settings_store, "get", return_value=45):
            result = live_capture_mod._live_capture_num("audioWatchdog.staleSeconds", 90)
            self.assertEqual(result, 45)
            self.assertIsInstance(result, int)

    def test_live_stream_rewind_bytes_missing_key_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value=None):
            self.assertEqual(
                live_capture_mod._live_capture_num("liveStreamRewindBytes", 64 * 1024),
                64 * 1024,
            )

    def test_live_stream_rewind_bytes_non_numeric_value_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value="not-a-number"):
            self.assertEqual(
                live_capture_mod._live_capture_num("liveStreamRewindBytes", 64 * 1024),
                64 * 1024,
            )


class GetLiveStreamPositionUsesSettingsBackedRewindBytes(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name)
        audio_file = self.cache_path / "commentary.aac"
        audio_file.write_bytes(b"x" * (200 * 1024))

    def test_no_explicit_rewind_bytes_uses_the_settings_backed_default(self):
        seek_byte, _ = LiveCaptureService.get_live_stream_position(self.cache_path)
        expected_rewind = live_capture_mod._live_capture_num(
            "liveStreamRewindBytes", 64 * 1024
        )
        self.assertEqual(expected_rewind, _OLD_LIVE_STREAM_REWIND_BYTES)
        file_size = (self.cache_path / "commentary.aac").stat().st_size
        self.assertEqual(seek_byte, max(0, file_size - expected_rewind))

    def test_settings_override_changes_the_seek_byte_with_no_explicit_argument(self):
        with mock.patch.object(settings_store, "get", return_value=1024):
            seek_byte, _ = LiveCaptureService.get_live_stream_position(self.cache_path)
        file_size = (self.cache_path / "commentary.aac").stat().st_size
        self.assertEqual(seek_byte, file_size - 1024)

    def test_explicit_rewind_bytes_argument_still_overrides_settings(self):
        with mock.patch.object(settings_store, "get", return_value=1024):
            seek_byte, _ = LiveCaptureService.get_live_stream_position(
                self.cache_path, rewind_bytes=512
            )
        file_size = (self.cache_path / "commentary.aac").stat().st_size
        self.assertEqual(seek_byte, file_size - 512)


class LiveCaptureSettingsOverridePropagatesToWatchdogs(unittest.TestCase):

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

    def test_overriding_stale_seconds_changes_the_stale_watchdog_comparison(self):
        self.sfile.write_text(json.dumps({
            "liveCapture": {"audioWatchdog": {"staleSeconds": 5}}
        }))
        svc = LiveCaptureService()
        cache_path = self.home / "cache"
        cache_path.mkdir()

        fake_sleep = mock.AsyncMock(side_effect=asyncio.CancelledError)
        with mock.patch("asyncio.sleep", new=fake_sleep):
            asyncio.run(svc._audio_stale_watchdog(cache_path))

        first_sleep_arg = fake_sleep.call_args_list[0][0][0]
        self.assertEqual(first_sleep_arg, 5)

    def test_overriding_one_watchdog_value_leaves_siblings_at_default(self):
        self.sfile.write_text(json.dumps({
            "liveCapture": {"audioWatchdog": {"checkIntervalSeconds": 3}}
        }))
        self.assertEqual(
            settings_store.get("liveCapture.audioWatchdog.checkIntervalSeconds"), 3
        )
        self.assertEqual(
            settings_store.get("liveCapture.audioWatchdog.staleSeconds"), _OLD_AUDIO_STALE_S
        )
        self.assertEqual(
            settings_store.get("liveCapture.audioWatchdog.windDownSeconds"),
            _OLD_AUDIO_WIND_DOWN_S,
        )
        self.assertEqual(
            settings_store.get("liveCapture.signalrWatchdog.stallSeconds"),
            _OLD_SIGNALR_STALL_S,
        )


class StaleWatchdogThresholdComparisonProducesIdenticalDecisions(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def _is_stale_and_should_restart(self, now, last_grow, last_non_heartbeat_ts):
        """Is stale and should restart."""
        stale_s = live_capture_mod._live_capture_num("audioWatchdog.staleSeconds", 90)
        wind_down_s = live_capture_mod._live_capture_num("audioWatchdog.windDownSeconds", 600)
        if (now - last_grow) < stale_s:
            return False
        if (now - last_non_heartbeat_ts) > wind_down_s:
            return False
        return True

    def test_not_stale_before_threshold(self):
        now = 1000.0
        self.assertFalse(self._is_stale_and_should_restart(now, now - 89, now))

    def test_stale_at_threshold_boundary_restarts(self):
        now = 1000.0
        self.assertTrue(self._is_stale_and_should_restart(now, now - 90, now))

    def test_stale_but_winding_down_does_not_restart(self):
        now = 1000.0
        self.assertFalse(
            self._is_stale_and_should_restart(now, now - 200, now - 601)
        )

    def test_stale_and_not_winding_down_restarts(self):
        now = 1000.0
        self.assertTrue(
            self._is_stale_and_should_restart(now, now - 200, now - 599)
        )


class SignalrStallWatchdogComparisonProducesIdenticalDecisions(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_age_below_threshold_does_not_reconnect(self):
        threshold = live_capture_mod._live_capture_num("signalrWatchdog.stallSeconds", 60)
        self.assertFalse(59 > threshold)

    def test_age_above_threshold_reconnects(self):
        threshold = live_capture_mod._live_capture_num("signalrWatchdog.stallSeconds", 60)
        self.assertTrue(61 > threshold)


class AudioPdtTrackerDefaultsMatchOldHardcodedConstants(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_start_poll_seconds_matches_old_constant(self):
        self.assertEqual(pdt_mod._pdt_num("startPollSeconds", 1.0), _OLD_START_POLL_S)

    def test_steady_poll_seconds_matches_old_constant(self):
        self.assertEqual(pdt_mod._pdt_num("steadyPollSeconds", 5.0), _OLD_STEADY_POLL_S)

    def test_ffmpeg_log_timeout_matches_old_constant(self):
        self.assertEqual(
            pdt_mod._pdt_num("ffmpegLogTimeoutSeconds", 20.0), _OLD_FF_TIMEOUT_S
        )

    def test_start_timeout_matches_old_constant(self):
        self.assertEqual(
            pdt_mod._pdt_num("startTimeoutSeconds", 60.0), _OLD_START_TIMEOUT_S
        )

    def test_playlist_fail_timeout_matches_old_constant(self):
        self.assertEqual(
            pdt_mod._pdt_num("playlistFailTimeoutSeconds", 90),
            _OLD_PLAYLIST_FAIL_TIMEOUT_S,
        )

    def test_live_start_index_matches_old_constant(self):
        self.assertEqual(
            pdt_mod._pdt_num("liveStartIndex", 3), _OLD_LIVE_START_INDEX
        )

    def test_sub_playlist_resolve_retries_matches_old_literal(self):
        self.assertEqual(
            pdt_mod._pdt_num("subPlaylistResolveRetries", 6),
            _OLD_SUB_PLAYLIST_RESOLVE_RETRIES,
        )

    def test_request_timeout_matches_old_literal(self):
        self.assertEqual(
            pdt_mod._pdt_num("requestTimeoutSeconds", 5), _OLD_REQUEST_TIMEOUT_S
        )

    def test_settings_defaults_json_values_match_old_constants(self):
        self.assertEqual(
            settings_store.get("audioPdtTracker.startPollSeconds"), _OLD_START_POLL_S
        )
        self.assertEqual(
            settings_store.get("audioPdtTracker.steadyPollSeconds"), _OLD_STEADY_POLL_S
        )
        self.assertEqual(
            settings_store.get("audioPdtTracker.ffmpegLogTimeoutSeconds"), _OLD_FF_TIMEOUT_S
        )
        self.assertEqual(
            settings_store.get("audioPdtTracker.startTimeoutSeconds"), _OLD_START_TIMEOUT_S
        )
        self.assertEqual(
            settings_store.get("audioPdtTracker.playlistFailTimeoutSeconds"),
            _OLD_PLAYLIST_FAIL_TIMEOUT_S,
        )
        self.assertEqual(
            settings_store.get("audioPdtTracker.liveStartIndex"), _OLD_LIVE_START_INDEX
        )
        self.assertEqual(
            settings_store.get("audioPdtTracker.subPlaylistResolveRetries"),
            _OLD_SUB_PLAYLIST_RESOLVE_RETRIES,
        )
        self.assertEqual(
            settings_store.get("audioPdtTracker.requestTimeoutSeconds"),
            _OLD_REQUEST_TIMEOUT_S,
        )

    def test_no_hardcoded_module_constants_remain(self):
        src = inspect.getsource(pdt_mod)
        for line in src.splitlines():
            self.assertFalse(line.startswith("START_POLL_S ="), line)
            self.assertFalse(line.startswith("STEADY_POLL_S ="), line)
            self.assertFalse(line.startswith("FF_TIMEOUT_S ="), line)
            self.assertFalse(line.startswith("START_TIMEOUT_S ="), line)
            self.assertFalse(line.startswith("PLAYLIST_FAIL_TIMEOUT_S ="), line)
            self.assertFalse(line.startswith("LIVE_START_INDEX ="), line)
        self.assertNotIn("for _ in range(6):", src)
        self.assertNotIn("requests.get(self.master_url, timeout=5)", src)
        self.assertNotIn("requests.get(self._sub_url, timeout=5)", src)


class AudioPdtTrackerFallbackSafety(unittest.TestCase):

    def test_missing_key_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value=None):
            self.assertEqual(pdt_mod._pdt_num("liveStartIndex", 3), 3)

    def test_non_numeric_value_falls_back_to_default(self):
        with mock.patch.object(settings_store, "get", return_value="nope"):
            self.assertEqual(pdt_mod._pdt_num("startTimeoutSeconds", 60.0), 60.0)

    def test_valid_override_is_coerced_to_default_type(self):
        with mock.patch.object(settings_store, "get", return_value=7):
            result = pdt_mod._pdt_num("liveStartIndex", 3)
            self.assertEqual(result, 7)
            self.assertIsInstance(result, int)


class AudioPdtTrackerSettingsOverridePropagatesToRealCallSites(unittest.TestCase):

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

    def test_overridden_live_start_index_changes_segs3_selection(self):
        self.sfile.write_text(json.dumps({"audioPdtTracker": {"liveStartIndex": 2}}))
        tracker = pdt_mod.PdtTracker.__new__(pdt_mod.PdtTracker)
        tracker.cache_path = self.home / "cache"
        tracker._stream_lag_fn = None
        tracker.cache_path.mkdir()
        now = __import__("datetime").datetime(2026, 8, 19, 12, 0, 0)
        segs = [
            {"seq": 1, "pdt": now, "dur": 6.0, "disc": False},
            {"seq": 2, "pdt": now, "dur": 6.0, "disc": False},
            {"seq": 3, "pdt": now, "dur": 6.0, "disc": False},
        ]
        self.assertTrue(tracker._anchor_from_segs3(segs))
        self.assertEqual(tracker._start_seq, 2)


class WatchdogCoroutinesExerciseSettingsBackedCallSitesEndToEnd(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name)

    def test_audio_session_end_watchdog_check_interval_sleep(self):
        svc = LiveCaptureService()
        fake_sleep = mock.AsyncMock(side_effect=asyncio.CancelledError)
        with mock.patch("asyncio.sleep", new=fake_sleep):
            asyncio.run(svc._audio_session_end_watchdog(self.cache_path))
        self.assertEqual(fake_sleep.call_args_list[0][0][0], _OLD_AUDIO_CHECK_S)

    def test_audio_stale_watchdog_two_iterations_reach_stale_and_wind_down_checks(self):
        settings_home = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(settings_home, ignore_errors=True))
        settings_file = settings_home / "settings.json"
        settings_file.write_text(json.dumps({
            "liveCapture": {"audioWatchdog": {
                "checkIntervalSeconds": 0.02,
                "staleSeconds": 0.01,
                "windDownSeconds": 10,
            }}
        }))
        patches = (
            mock.patch.object(settings_store, "SETTINGS_FILE", settings_file),
            mock.patch.object(settings_store, "DATA_HOME", settings_home),
            mock.patch.object(settings_store, "_cache", None),
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        svc = LiveCaptureService()
        audio_file = self.cache_path / "commentary.aac"
        audio_file.write_bytes(b"x" * 100)
        svc._audio_url = "http://example.test/master.m3u8"
        svc._audio_process = mock.Mock()
        restarted = {"hit": False}

        def fake_start_audio(url, cache_path):
            restarted["hit"] = True

        svc._start_audio = fake_start_audio

        async def _run():
            task = asyncio.create_task(svc._audio_stale_watchdog(self.cache_path))
            for _ in range(100):
                if restarted["hit"]:
                    break
                await asyncio.sleep(0.02)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        asyncio.run(_run())
        self.assertTrue(restarted["hit"])

    def test_signalr_stall_watchdog_startup_grace_and_age_comparison(self):
        svc = LiveCaptureService()
        fake_client = mock.Mock()
        fake_client.is_alive = True
        fake_client.is_connected = True
        fake_client.last_message_age = 9999.0
        fake_client.force_reconnect = mock.Mock()

        fake_sleep = mock.AsyncMock(side_effect=[None, None, asyncio.CancelledError()])
        with mock.patch("asyncio.sleep", new=fake_sleep):
            asyncio.run(svc._signalr_stall_watchdog(fake_client))

        self.assertEqual(fake_sleep.call_args_list[0][0][0], _OLD_SIGNALR_STALL_S)
        fake_client.force_reconnect.assert_called_once()


class PdtTrackerRunLoopExercisesSettingsBackedCallSitesEndToEnd(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache_path = Path(self.tmp.name)

    def _tracker_with_fake_stop_after(self, n_loop_iterations: int):
        tracker = pdt_mod.PdtTracker("http://master.test/master.m3u8", self.cache_path)
        calls = {"n": 0}

        def fake_wait(timeout=None):
            calls["n"] += 1
            return calls["n"] > n_loop_iterations

        tracker._stop_evt.wait = fake_wait
        tracker._stop_evt.is_set = lambda: False
        return tracker

    def test_run_success_path_covers_resolve_and_main_loop_reads(self):
        tracker = self._tracker_with_fake_stop_after(1)
        playlist_text = (
            "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1\n"
            "#EXT-X-PROGRAM-DATE-TIME:2026-08-19T12:00:00.000Z\n"
            "#EXTINF:6.0,\nseg1.aac\n"
        )
        fake_resp = mock.Mock()
        fake_resp.text = playlist_text
        fake_resp.raise_for_status = mock.Mock()

        with mock.patch.object(pdt_mod, "requests") as fake_requests:
            fake_requests.get.return_value = fake_resp
            fake_requests.RequestException = Exception
            tracker.run()

        for call in fake_requests.get.call_args_list:
            self.assertEqual(call.kwargs.get("timeout"), _OLD_REQUEST_TIMEOUT_S)
        self.assertGreaterEqual(fake_requests.get.call_count, 2)

    def test_run_resolve_failure_exhausts_settings_backed_retry_count(self):
        tracker = self._tracker_with_fake_stop_after(1)

        class _FakeRequestException(Exception):
            pass

        with mock.patch.object(pdt_mod, "requests") as fake_requests:
            fake_requests.RequestException = _FakeRequestException
            fake_requests.get.side_effect = _FakeRequestException("boom")
            tracker.run()

        self.assertEqual(fake_requests.get.call_count, _OLD_SUB_PLAYLIST_RESOLVE_RETRIES)

    def test_run_main_loop_playlist_fetch_failure_covers_fail_timeout_branch(self):
        tracker = self._tracker_with_fake_stop_after(1)

        class _FakeRequestException(Exception):
            pass

        resolve_resp = mock.Mock()
        resolve_resp.text = "#EXTM3U\n#EXTINF:6.0,\nseg1.aac\n"
        resolve_resp.raise_for_status = mock.Mock()

        call_state = {"n": 0}

        def fake_get(url, timeout=None):
            call_state["n"] += 1
            if call_state["n"] == 1:
                return resolve_resp
            raise _FakeRequestException("boom")

        with mock.patch.object(pdt_mod, "requests") as fake_requests:
            fake_requests.RequestException = _FakeRequestException
            fake_requests.get.side_effect = fake_get
            tracker.run()

        self.assertGreaterEqual(call_state["n"], 2)


class OutOfScopeAndSuperseded(unittest.TestCase):

    def test_signalr_client_call_shape_unchanged(self):
        src = inspect.getsource(live_capture_mod)
        self.assertIn(
            "F1SignalRClient(\n"
            "                cache_path=cache_path,\n"
            "                timeout=0,\n"
            "                is_race=is_race,\n"
            "                scheduled_window=capture.get(\"scheduled_window\"),\n"
            "            )",
            src,
        )

    def test_signalr_check_seconds_and_audio_max_s_remain_hardcoded(self):
        src = inspect.getsource(live_capture_mod)
        self.assertIn("_SIGNALR_CHECK_S = 15", src)
        self.assertIn("_AUDIO_MAX_S = 6 * 3600", src)

    def test_session_end_watchdog_old_mechanism_absent(self):
        src = inspect.getsource(live_capture_mod)
        self.assertNotIn("trim", src.lower())


if __name__ == "__main__":
    unittest.main()
