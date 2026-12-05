"""Hs4n2ga2 rotation map refresh."""
import asyncio
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import settings as settings_store
import app.services.live_capture as live_capture_mod
from app.services.live_capture import LiveCaptureService
from app.processing.session import SessionEngine

SEGS_A = [{"start_utc": "2026-10-04T13:00:00Z", "duration": 600.0}]
SEGS_B = SEGS_A + [{"start_utc": "2026-10-04T13:10:02Z", "duration": 0.5}]


class _SettingsIsolation(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name)
        self.sfile = self.path / "settings.json"
        for p in (
            mock.patch.object(settings_store, "SETTINGS_FILE", self.sfile),
            mock.patch.object(settings_store, "DATA_HOME", self.path),
            mock.patch.object(settings_store, "_cache", None),
        ):
            p.start()
            self.addCleanup(p.stop)


class LiveAudioMapRefreshOnRotationTests(_SettingsIsolation):

    def setUp(self):
        super().setUp()
        (self.path / "commentary.aac").write_bytes(b"x")
        self.engine = SessionEngine(self.path, "s")
        self.engine._audio_info = {"segments": list(SEGS_A)}
        self.broadcasts = []

        async def _bc(msg):
            self.broadcasts.append(msg)

        self.engine._broadcast = _bc
        self.engine._build_audio_info_for_client = lambda: dict(self.engine._audio_info)
        self.builds = []
        self.next_segs = list(SEGS_A)

        def _build():
            self.builds.append(1)
            return list(self.next_segs)

        self.engine._build_audio_segments = _build

    def _tick(self, n=1):
        for _ in range(n):
            asyncio.run(self.engine._refresh_live_audio_map())

    def _rotate(self, idx):
        (self.path / f"commentary.{idx:03d}.aac").write_bytes(b"x")

    def test_no_rebuild_before_periodic_tick_without_rotation(self):
        self._tick(14)
        self.assertEqual(self.builds, [])
        self.assertEqual(self.broadcasts, [])

    def test_periodic_tick_still_rebuilds_every_fifteenth_tick(self):
        self._tick(15)
        self.assertEqual(len(self.builds), 1)

    def test_rotation_triggers_rebuild_on_the_next_tick(self):
        self._tick(3)
        self._rotate(1)
        self.next_segs = list(SEGS_B)
        self._tick(1)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(self.engine._audio_info["segments"], SEGS_B)
        self.assertEqual(len(self.broadcasts), 1)
        self.assertEqual(self.broadcasts[0]["topic"], "session:audio")
        self.assertEqual(self.broadcasts[0]["data"]["segments"], SEGS_B)

    def test_rotation_rebuilds_only_once(self):
        self._tick(2)
        self._rotate(1)
        self.next_segs = list(SEGS_B)
        self._tick(3)
        self.assertEqual(len(self.builds), 1)

    def test_rotation_present_at_first_tick_is_not_a_rotation(self):
        self._rotate(1)
        self._tick(1)
        self.assertEqual(self.builds, [])

    def test_unchanged_map_after_rotation_is_not_broadcast(self):
        self._tick(1)
        self._rotate(1)
        self._tick(1)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(self.broadcasts, [])

    def test_failed_build_is_retried_on_the_next_tick(self):
        self._tick(1)
        self._rotate(1)
        self.next_segs = list(SEGS_B)
        calls = {"n": 0}
        ok = self.engine._build_audio_segments

        def _flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("boom")
            return ok()

        self.engine._build_audio_segments = _flaky
        with self.assertLogs("app.processing.session", level="ERROR"):
            self._tick(1)
        self._tick(1)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(self.engine._audio_info["segments"], SEGS_B)

    def test_live_rates_loop_refreshes_map_on_rotation(self):
        self._tick(1)
        self._rotate(1)
        self.next_segs = list(SEGS_B)
        self.engine._live = True
        self.engine._running = True
        sleep = mock.AsyncMock(side_effect=[None, asyncio.CancelledError()])
        with mock.patch("app.processing.session.asyncio.sleep", sleep):
            asyncio.run(self.engine._live_rates_loop())
        self.assertEqual(self.engine._audio_info["segments"], SEGS_B)
        self.assertEqual([m["topic"] for m in self.broadcasts],
                         ["status:rates", "session:audio"])

    def test_rotation_rebuild_repeats_while_last_segment_has_zero_duration(self):
        self._tick(1)
        self._rotate(1)
        self.next_segs = SEGS_A + [{"start_utc": "2026-10-04T13:10:02Z", "duration": 0.0}]
        self._tick(1)
        self.next_segs = list(SEGS_B)
        self._tick(1)
        self.assertEqual(len(self.builds), 2)
        self.assertEqual(self.engine._audio_info["segments"], SEGS_B)
        self._tick(3)
        self.assertEqual(len(self.builds), 2)

    def test_rotation_rebuild_repeats_while_last_segment_has_no_start(self):
        self._tick(1)
        self._rotate(1)
        self.next_segs = SEGS_A + [{"start_utc": None, "duration": 1.2}]
        self._tick(2)
        self.next_segs = list(SEGS_B)
        self._tick(1)
        self.assertEqual(len(self.builds), 3)
        self.assertEqual(self.engine._audio_info["segments"], SEGS_B)

    def test_audio_info_change_triggers_rebuild(self):
        info = self.path / "audio_info.json"
        info.write_text(json.dumps({"start_utc": "2026-10-04T13:10:02Z", "pdt_anchored": False}))
        self._tick(1)
        corrected = SEGS_A + [{"start_utc": "2026-10-04T13:09:59.876Z", "duration": 2.5}]
        info.write_text(json.dumps({"start_utc": "2026-10-04T13:09:59.876Z", "pdt_anchored": True}))
        self.next_segs = corrected
        self._tick(1)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(self.broadcasts[-1]["data"]["segments"], corrected)
        self._tick(2)
        self.assertEqual(len(self.builds), 1)

    def test_start_inside_incomplete_rotation_rebuilds_on_first_tick(self):
        self._rotate(1)
        self.engine._audio_info = {"segments": SEGS_A + [
            {"start_utc": "2026-10-04T13:10:02Z", "duration": 0.0}]}
        self.next_segs = list(self.engine._audio_info["segments"])
        self._tick(1)
        self.assertEqual(len(self.builds), 1)
        self.next_segs = list(SEGS_B)
        self._tick(1)
        self.assertEqual(len(self.builds), 2)
        self.assertEqual(self.engine._audio_info["segments"], SEGS_B)
        self._tick(3)
        self.assertEqual(len(self.builds), 2)

    def test_start_without_loaded_segments_rebuilds_on_first_tick(self):
        self.engine._audio_info = {}
        self.next_segs = list(SEGS_A)
        self._tick(1)
        self.assertEqual(len(self.builds), 1)
        self.assertEqual(self.engine._audio_info["segments"], SEGS_A)

    def test_no_broadcast_when_client_info_is_empty(self):
        self._tick(1)
        self._rotate(1)
        self.next_segs = list(SEGS_B)
        self.engine._build_audio_info_for_client = lambda: None
        self._tick(1)
        self.assertEqual(self.engine._audio_info["segments"], SEGS_B)
        self.assertEqual(self.broadcasts, [])


class RotatedSegmentProbeCacheTests(_SettingsIsolation):
    """Rotated segment probe cache tests."""

    def setUp(self):
        super().setUp()
        self.engine = SessionEngine(self.path, "s")
        self.probes = {}
        self.durations = {"commentary.001.aac": 600.0, "commentary.002.aac": 610.0,
                          "commentary.003.aac": 620.0, "commentary.aac": ""}
        for name in ("commentary.001.aac", "commentary.002.aac"):
            (self.path / name).write_bytes(b"rotated")
        (self.path / "commentary.aac").write_bytes(b"")

        def fake_run(cmd, **kw):
            name = Path(cmd[-1]).name
            self.probes[name] = self.probes.get(name, 0) + 1
            d = self.durations[name]
            if isinstance(d, Exception):
                raise d
            return mock.Mock(stdout=f"{d}\n")

        patcher = mock.patch("subprocess.run", side_effect=fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_rotated_files_are_probed_once_across_builds(self):
        for _ in range(3):
            out = self.engine._build_audio_segments()
        self.assertEqual([s["duration"] for s in out], [600.0, 610.0, 0.0])
        self.assertEqual(self.probes, {"commentary.001.aac": 1, "commentary.002.aac": 1,
                                       "commentary.aac": 3})

    def test_new_rotation_probes_only_the_new_file(self):
        self.engine._build_audio_segments()
        (self.path / "commentary.003.aac").write_bytes(b"rotated")
        out = self.engine._build_audio_segments()
        self.assertEqual([s["duration"] for s in out], [600.0, 610.0, 620.0, 0.0])
        self.assertEqual(self.probes, {"commentary.001.aac": 1, "commentary.002.aac": 1,
                                       "commentary.003.aac": 1, "commentary.aac": 2})

    def test_rotated_file_is_reprobed_when_its_size_changes(self):
        self.engine._build_audio_segments()
        (self.path / "commentary.001.aac").write_bytes(b"rotated and longer")
        self.durations["commentary.001.aac"] = 601.0
        out = self.engine._build_audio_segments()
        self.assertEqual(out[0]["duration"], 601.0)
        self.assertEqual(self.probes["commentary.001.aac"], 2)

    def test_failed_rotated_probe_is_retried(self):
        self.durations["commentary.001.aac"] = subprocess.TimeoutExpired("ffprobe", 10)
        self.assertEqual(self.engine._build_audio_segments()[0]["duration"], 0.0)
        self.durations["commentary.001.aac"] = 600.0
        self.assertEqual(self.engine._build_audio_segments()[0]["duration"], 600.0)
        self.assertEqual(self.probes["commentary.001.aac"], 2)

    def test_rotated_file_vanishing_before_stat_is_probed_without_cache(self):
        real_stat = Path.stat

        def flaky_stat(path, *a, **kw):
            if path.name == "commentary.001.aac":
                raise FileNotFoundError(str(path))
            return real_stat(path, *a, **kw)

        with mock.patch.object(Path, "stat", flaky_stat):
            self.engine._build_audio_segments()
            self.engine._build_audio_segments()
        self.assertEqual(self.probes["commentary.001.aac"], 2)

    def test_permanently_incomplete_rotation_probes_rotated_files_once(self):
        self.engine._live = True
        self.engine._audio_info = {"segments": [
            {"start_utc": None, "duration": 600.0}, {"start_utc": None, "duration": 610.0},
            {"start_utc": None, "duration": 0.0}]}
        self.engine._broadcast = mock.AsyncMock()
        self.engine._build_audio_info_for_client = lambda: None
        for _ in range(10):
            asyncio.run(self.engine._refresh_live_audio_map())
        self.assertEqual(self.probes, {"commentary.001.aac": 1, "commentary.002.aac": 1,
                                       "commentary.aac": 10})


class FfmpegLiveStartIndexFromSettingsTests(_SettingsIsolation):

    def _ffmpeg_args(self):
        cache = self.path / "cache"
        cache.mkdir()
        svc = LiveCaptureService()
        svc._finalised_seen = False
        with mock.patch.object(live_capture_mod.subprocess, "Popen") as popen, \
                mock.patch("app.services.audio_pdt_tracker.PdtTracker"):
            svc._start_audio("http://example.test/master.m3u8", cache)
        args = popen.call_args[0][0]
        return args[args.index("-live_start_index") + 1]

    def test_default_is_unchanged_minus_three(self):
        self.assertEqual(self._ffmpeg_args(), "-3")

    def test_follows_audio_pdt_tracker_live_start_index(self):
        self.sfile.write_text(json.dumps({"audioPdtTracker": {"liveStartIndex": 5}}))
        settings_store._cache = None
        self.assertEqual(self._ffmpeg_args(), "-5")


if __name__ == "__main__":
    unittest.main()
