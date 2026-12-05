"""Weather capture lifecycle."""

import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app import main
from app.services import live_capture as live_capture_module
from app.services import weather_forecast as wf
from app.services import weather_radar as wr
from app.services.live_capture import LiveCaptureService
from tests.integration.test_live_capture_preprocessor_deferral import (
    _DISCONNECT, _FakeClientWithQueue)
from tests.regression.test_979_option_c_preprocessor_reattach import GRACE_S, _Spy

GENERATING = {"type": "timing", "topic": "ArchiveStatus", "data": {"Status": "Generating"}}
EVENT = "Austin Grand Prix"
STYPE = "Practice"
YEAR = 2026


async def idle_loop(self):
    await asyncio.Event().wait()


GEO = {"width_m": 72000.0, "height_m": 72000.0, "circuit_frac_x": 0.5, "circuit_frac_y": 0.5,
       "zoom": 10, "tiles": 2, "raster_px": 4}


async def _poll_one(session_dir=None):
    return 1_700_000_000


class _ExplodingQueue:
    async def get(self):
        raise RuntimeError("signalr feed exploded")


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _Spy.instances = []
        _Spy.events = []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.service = LiveCaptureService(cache_dir=str(self.root))
        self.service._start_audio = lambda *a, **k: None
        self.queue = asyncio.Queue()
        self.queue_factory = lambda: self.queue
        for p in (
            mock.patch.object(live_capture_module, "SessionPreProcessor", _Spy),
            mock.patch.object(LiveCaptureService, "_preprocessor_grace_s",
                              lambda self: GRACE_S, create=True),
            mock.patch.object(live_capture_module, "F1SignalRClient",
                              lambda cache_path, timeout, is_race=None, scheduled_window=None:
                              _FakeClientWithQueue(self.queue_factory(), is_race=is_race)),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._reset_singletons)
        self.addAsyncCleanup(self._drain)

    def _reset_singletons(self):
        for cap in (wf.forecast_capture, wr.radar_capture):
            task = cap._task
            if task is not None and not task.done():
                task.cancel()
            cap._task = None
            cap._active_key = None
            cap._session_dir = None
            cap._stop_at = None

    async def _drain(self):
        for entry in list(getattr(self.service, "_lingering", {}).values()):
            await self.service._finalise_lingering(entry)
        for task in list(self.service._tasks.values()):
            if not task.done():
                task.cancel()

    async def start_session(self, name=STYPE, service=None):
        service = service or self.service
        sid, started = await service.start_live(YEAR, "2026_Austin", STYPE, name)
        self.assertTrue(started)
        return sid, service.cache_path_for(sid)

    def assert_both_active(self, key):
        self.assertTrue(wf.forecast_capture.active, "forecast capture is not active")
        self.assertTrue(wr.radar_capture.active, "radar capture is not active")
        self.assertEqual(wf.forecast_capture.active_key, str(key))
        self.assertEqual(wr.radar_capture.active_key, str(key))

    def assert_both_stopped(self, when):
        self.assertFalse(wf.forecast_capture.active, f"forecast capture still active {when}")
        self.assertFalse(wr.radar_capture.active, f"radar capture still active {when}")
        self.assertIsNone(wf.forecast_capture.active_key, f"forecast key kept {when}")
        self.assertIsNone(wr.radar_capture.active_key, f"radar key kept {when}")

    async def go_generating(self, key=None, queue=None):
        (queue or self.queue).put_nowait(GENERATING)
        for _ in range(100):
            if wr.radar_capture.active and (key is None or wr.radar_capture.active_key == str(key)):
                return
            await asyncio.sleep(0.01)

    def ensure_started(self, cache_path):
        wf.forecast_capture.start(cache_path, EVENT)
        wr.radar_capture.start(cache_path, EVENT)


class _Idle(_Base):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(wf.ForecastCapture, "_loop", idle_loop),
                  mock.patch.object(wr.WeatherRadarCapture, "_loop", idle_loop)):
            p.start()
            self.addCleanup(p.stop)


class StartWithTheLiveCapture(_Idle):
    async def test_ac_b1_a_successful_start_live_starts_forecast_now_and_radar_on_generating(self):
        sid, cache_path = await self.start_session()
        self.assertTrue(wf.forecast_capture.active)
        self.assertFalse(wr.radar_capture.active, "radar must not start before Generating")
        await self.go_generating()
        self.assert_both_active(cache_path)

    async def test_ac_b1_start_does_not_depend_on_a_next_session_or_a_time_window(self):
        sid, cache_path = await self.start_session()
        await self.go_generating()
        self.assert_both_active(cache_path)
        self.assertIsNone(wf.forecast_capture._stop_at)
        self.assertIsNone(wr.radar_capture._stop_at)

    async def test_ac_b1_a_refused_start_live_starts_no_weather_capture(self):
        sid, cache_path = await self.start_session()
        self._reset_singletons()
        sid2, started = await self.service.start_live(YEAR, "2026_Austin", STYPE, "Practice 2")
        self.assertFalse(started)
        self.assertFalse(wf.forecast_capture.active)
        self.assertFalse(wr.radar_capture.active)

    async def test_ac_b7_a_restarted_server_restarts_both_captures_for_the_existing_directory(self):
        sid, cache_path = await self.start_session()
        (cache_path / "live.jsonl").write_text("{}\n")
        (cache_path / "weather").mkdir()
        self.queue.put_nowait(_DISCONNECT)
        await asyncio.wait_for(self.service._tasks[sid], 5)
        self._reset_singletons()
        restarted = LiveCaptureService(cache_dir=str(self.root))
        restarted._start_audio = lambda *a, **k: None
        self.queue = asyncio.Queue()
        sid2, same_path = await self.start_session(service=restarted)
        self.assertEqual(same_path, cache_path)
        await self.go_generating()
        self.assert_both_active(cache_path)
        self.queue.put_nowait(_DISCONNECT)
        await asyncio.wait_for(restarted._tasks[sid2], 5)


class StopWithTheLiveCapture(_Idle):
    async def test_ac_b2_normal_end_of_the_capture_stops_both_captures_at_once(self):
        sid, cache_path = await self.start_session()
        self.ensure_started(cache_path)
        self.assert_both_active(cache_path)
        self.queue.put_nowait(_DISCONNECT)
        await asyncio.wait_for(self.service._tasks[sid], 5)
        self.assert_both_stopped("after the live capture completed")

    async def test_ac_b2_manual_stop_of_the_capture_stops_both_captures_at_once(self):
        sid, cache_path = await self.start_session()
        self.ensure_started(cache_path)
        task = self.service._tasks[sid]
        await self.service.stop(sid)
        self.assertTrue(task.done())
        self.assert_both_stopped("after the live capture was stopped manually")

    async def test_ac_b2_capture_that_ends_in_error_stops_both_captures_at_once(self):
        self.queue_factory = _ExplodingQueue
        sid, cache_path = await self.start_session()
        self.ensure_started(cache_path)
        await asyncio.wait_for(self.service._tasks[sid], 5)
        self.assertEqual(self.service._captures[sid]["status"].value
                         if hasattr(self.service._captures[sid]["status"], "value")
                         else self.service._captures[sid]["status"], "error")
        self.assert_both_stopped("after the live capture ended in error")

    async def test_ac_b2_a_reconnecting_status_is_not_an_end(self):
        sid, cache_path = await self.start_session()
        self.ensure_started(cache_path)
        self.queue.put_nowait({"type": "status", "status": "reconnecting"})
        await asyncio.sleep(0.1)
        self.assertFalse(self.service._tasks[sid].done())
        self.assert_both_active(cache_path)

    async def test_ac_b2_stopping_only_the_ended_session_leaves_nothing_else_running(self):
        sid, cache_path = await self.start_session()
        self.ensure_started(cache_path)
        self.queue.put_nowait(_DISCONNECT)
        await asyncio.wait_for(self.service._tasks[sid], 5)
        self.ensure_started(cache_path)
        self.assert_both_active(cache_path)
        wf.forecast_capture.stop()
        wr.radar_capture.stop()
        self.assert_both_stopped("after an explicit stop")


class NoWritesAfterTheStop(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sess = Path(self.tmp.name) / "2026" / "Austin" / "Practice"
        self.sess.mkdir(parents=True)
        self.gate = asyncio.Event()
        self.entered = asyncio.Event()

    def tearDown(self):
        for cap in (wf.forecast_capture, wr.radar_capture):
            cap.stop()

    async def test_ac_b3_a_forecast_fetch_in_flight_at_the_stop_is_discarded(self):
        async def slow(_dir):
            self.entered.set()
            await self.gate.wait()
            return {"time": ["2026-10-24T17:00"], "weather_code": [0]}

        with mock.patch.object(wf, "fetch_forecast", slow):
            wf.forecast_capture.start(self.sess, EVENT)
            await asyncio.wait_for(self.entered.wait(), 5)
            wf.forecast_capture.stop()
            self.gate.set()
            for _ in range(5):
                await asyncio.sleep(0)
        self.assertFalse((self.sess / wf.FORECAST_FILE).exists())
        self.assertFalse(wf.forecast_capture.active)

    def radar_patches(self, fetch, writes, **extra):
        import contextlib
        stack = contextlib.ExitStack()
        rec = lambda *a, **k: writes.append(a)
        pairs = {
            "fetch_composite": fetch,
            "save_tile": rec,
            "save_contours": rec,
            "_emit_radar_updated": rec,
            "_emit_weather_alert": rec,
            "_emit_weather_tile": rec,
            "_latest_wind_direction_deg": lambda *a: None,
        }
        pairs.update(extra)
        for name, fn in pairs.items():
            stack.enter_context(mock.patch.object(wr, name, fn))
        stack.enter_context(mock.patch.object(wr, "poll_snapshot", _poll_one))
        stack.enter_context(mock.patch.object(
            wr.WeatherRadarCapture, "_maybe_emit_extent", lambda self, now: None))
        stack.enter_context(mock.patch(
            "app.services.weather_contours.build_contour_json", lambda *a, **k: {"alert": {}}))
        return stack

    async def test_ac_b3_a_radar_fetch_in_flight_at_the_stop_is_discarded(self):
        import numpy as np

        async def slow(_dir, snapshot=None, offset_s=0):
            self.entered.set()
            await self.gate.wait()
            return np.zeros((4, 4)), {}

        async def ready(*a):
            return True

        writes = []
        with self.radar_patches(slow, writes, wait_for_start_time=ready):
            wr.radar_capture.start(self.sess, EVENT)
            await asyncio.wait_for(self.entered.wait(), 5)
            wr.radar_capture.stop()
            self.gate.set()
            for _ in range(10):
                await asyncio.sleep(0)
            await asyncio.sleep(0.1)
        self.assertEqual(writes, [])
        self.assertFalse((self.sess / "weather").exists())
        self.assertFalse(wr.radar_capture.active)

    async def test_ac_b3_a_stopped_radar_capture_waiting_for_the_session_db_writes_nothing(self):
        import numpy as np

        async def fetch(_dir, snapshot=None, offset_s=0):
            return np.full((4, 4), 40, dtype=np.uint8), dict(GEO)

        db_ready = []
        polls = []

        def read_start_time(_dir):
            polls.append(1)
            return datetime(2026, 10, 24, 17, 0, tzinfo=timezone.utc) if db_ready else None

        writes = []
        with self.radar_patches(fetch, writes, read_start_time=read_start_time,
                                READY_WAIT_TIMEOUT_S=30.0, READY_POLL_INTERVAL_S=0.02):
            wr.radar_capture.start(self.sess, EVENT)
            await asyncio.sleep(0.2)
            self.assertTrue(polls, "the capture never reached the wait for the session DB")
            wr.radar_capture.stop()
            writes.clear()
            db_ready.append(True)
            await asyncio.sleep(0.4)
        self.assertEqual(writes, [])


class NextSessionOverlap(_Base):
    async def test_ac_b6_switching_the_radar_capture_leaves_only_the_new_directory_active(self):
        first, second = self.root / "x", self.root / "y"
        first.mkdir()
        second.mkdir()
        seen = []

        async def fetch(session_dir, snapshot=None, offset_s=0):
            seen.append(session_dir)
            return None

        with mock.patch.object(wr, "fetch_composite", fetch), \
                mock.patch.object(wr, "poll_snapshot", _poll_one):
            wr.radar_capture.start(first, EVENT)
            await asyncio.sleep(0.05)
            wr.radar_capture.start(second, EVENT)
            await asyncio.sleep(0.05)
        self.assertTrue(wr.radar_capture.active)
        self.assertEqual(wr.radar_capture.active_key, str(second))
        self.assertEqual(seen, [first, second])

    async def test_ac_b6_switching_the_forecast_capture_leaves_only_the_new_directory_active(self):
        first, second = self.root / "x", self.root / "y"
        first.mkdir()
        second.mkdir()
        seen = []

        async def fetch(session_dir):
            seen.append(session_dir)
            return None

        with mock.patch.object(wf, "fetch_forecast", fetch):
            wf.forecast_capture.start(first, EVENT)
            await asyncio.sleep(0.05)
            wf.forecast_capture.start(second, EVENT)
            await asyncio.sleep(0.05)
        self.assertEqual(wf.forecast_capture.active_key, str(second))
        self.assertEqual(seen, [first, second])

    async def test_ac_b6_a_missed_stop_of_the_previous_session_is_cleaned_up_by_the_next_start(self):
        for p in (mock.patch.object(wf.ForecastCapture, "_loop", idle_loop),
                  mock.patch.object(wr.WeatherRadarCapture, "_loop", idle_loop)):
            p.start()
            self.addCleanup(p.stop)
        stale = self.root / "stale"
        stale.mkdir()
        self.ensure_started(stale)
        sid, cache_path = await self.start_session("Practice 2")
        self.assertNotEqual(cache_path, stale)
        await self.go_generating(cache_path)
        self.assertEqual(wr.radar_capture.active_key, str(cache_path))
        self.assert_both_active(cache_path)


class ServerShutdown(unittest.IsolatedAsyncioTestCase):
    async def test_ac_b4_server_shutdown_still_stops_both_captures(self):
        from tests.test_track_map_shutdown import _lifespan_patches
        live, patches = _lifespan_patches()
        forecast, radar = mock.MagicMock(), mock.MagicMock()
        patches = patches + (mock.patch.object(main, "forecast_capture", forecast),
                             mock.patch.object(main, "radar_capture", radar))
        for p in patches:
            p.start()
        try:
            async with main.lifespan(main.app):
                await asyncio.sleep(0.01)
        finally:
            for p in reversed(patches):
                p.stop()
        forecast.stop.assert_called_once_with()
        radar.stop.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
