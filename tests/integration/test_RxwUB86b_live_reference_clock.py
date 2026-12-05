import asyncio
import json
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.processing.database import SessionDatabase
from app.processing.session import SessionEngine
from app.services import live_capture as live_capture_module
from app.services.live_capture import CaptureStatus, LiveCaptureService

T0 = datetime(2026, 9, 4, 10, 17, 0, tzinfo=timezone.utc)


class _FakeCapture:
    def __init__(self):
        self.generation = 0
        self.capturing = True

    def caught_up_generation(self, path):
        return self.generation

    def is_capturing_path(self, path):
        return self.capturing

    def is_caught_up(self, path):
        return True


class _LiveHarness(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.session_path = root / "cache" / "2026" / "2026-09-06_Monza" / "Practice1"
        self.session_path.mkdir(parents=True)
        self.db = SessionDatabase(self.session_path, db_path=root / "s.db")
        self.db.open()
        self.addCleanup(self.db.close)
        self.engine = SessionEngine(self.session_path, "2026_2026-09-06_Monza_Practice1",
                                    session_type="practice", live=True)
        self.engine._db = self.db
        self.engine._start_time = T0
        self.engine._capture_attached = True
        self.engine._audio_edge_offset = lambda: None
        self.engine._live_delay_ms = lambda: 0
        self.db.set_meta("start_time", T0.isoformat())

        self.capture = _FakeCapture()
        self.wall_s = 0.0
        self.wall_step_s = 0.0
        self.mono = [1_000_000.0]
        mock_dt = mock.MagicMock(wraps=datetime)
        mock_dt.now.side_effect = lambda *a, **k: T0 + timedelta(seconds=self.wall_s + self.wall_step_s)
        mock_dt.fromisoformat.side_effect = datetime.fromisoformat
        for p in (
            mock.patch("app.processing.session.datetime", mock_dt),
            mock.patch("app.processing.session.time.monotonic", side_effect=lambda: self.mono[0]),
            mock.patch("app.processing.session.live_capture", self.capture),
        ):
            p.start()
            self.addCleanup(p.stop)

    def at(self, wall_s):
        self.mono[0] += wall_s - self.wall_s
        self.wall_s = wall_s

    def rows(self, *offsets_ms, topic="heartbeat"):
        self.db.save_messages([(ms, topic, json.dumps({"ms": ms})) for ms in offsets_ms])

    def backfill_then_catch_up(self, backfill_end_ms=600_000, caught_up_at_s=605.0):
        self.rows(*range(0, backfill_end_ms + 1, 1000))
        self.at(caught_up_at_s - 1.0)
        self.engine._live_edge_ms()
        self.at(caught_up_at_s)
        self.capture.generation = 1
        self.engine._live_edge_ms()

    def first_live_row(self, offset_ms=601_000, wall_s=606.5):
        self.at(wall_s)
        self.rows(offset_ms)
        self.engine._live_edge_ms()
        return wall_s - offset_ms / 1000.0


class ReferenceFromTheFirstLiveRow(_LiveHarness):
    """Reference from the first live row."""

    def test_ceiling_is_wall_minus_reference(self):
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - r_s) * 1000)))

    def test_ceiling_advances_with_no_new_rows(self):
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        self.at(710.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((710.0 - r_s) * 1000)))

    def test_audio_edge_caps_the_ceiling(self):
        self.backfill_then_catch_up()
        self.first_live_row()
        self.engine._audio_edge_offset = lambda: 690.0
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 690_000)

    def test_reference_uses_the_newest_row_of_the_first_live_batch(self):
        self.backfill_then_catch_up()
        self.at(606.5)
        self.rows(600_500, 601_000)
        self.engine._live_edge_ms()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - (606.5 - 601.0)) * 1000)))

    def test_ceiling_does_not_depend_on_a_map_file(self):
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        (self.session_path.parent / "trackMap.svg").write_text("<svg/>")
        (self.session_path.parent / "trackMetadata.json").write_text("{}")
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - r_s) * 1000)))


class SilentStreamKeepsRunning(_LiveHarness):
    """Silent stream keeps running."""

    def test_ceiling_grows_through_sixty_silent_seconds(self):
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        ceilings = []
        for wall in (630.0, 650.0, 670.0, 690.0):
            self.at(wall)
            ceilings.append(self.engine._live_edge_ms())
        self.assertEqual([b - a for a, b in zip(ceilings, ceilings[1:])], [20_000, 20_000, 20_000])
        self.assertEqual(ceilings[-1], int(round((690.0 - r_s) * 1000)))
        self.assertFalse(self.engine._data_live)

    def test_duration_follows_the_growing_ceiling(self):
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        self.at(670.0)
        self.engine._update_duration()
        self.assertAlmostEqual(self.engine._duration, 670.0 - r_s, places=3)


class EndOfStreamFreezes(_LiveHarness):
    """End of stream freezes."""

    def test_session_ended_freezes_at_the_data_edge(self):
        self.backfill_then_catch_up()
        self.first_live_row()
        self.at(610.0)
        self.db.save_messages([(605_000, "trackStatus", json.dumps({"message": "SESSION ENDED"}))])
        self.assertEqual(self.engine._live_edge_ms(), 605_000)
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 605_000)

    def test_capture_stopped_freezes_at_the_data_edge(self):
        self.backfill_then_catch_up()
        self.first_live_row()
        self.at(608.0)
        self.rows(603_000)
        self.capture.capturing = False
        self.assertEqual(self.engine._live_edge_ms(), 603_000)
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 603_000)

    def test_duration_is_set_to_the_frozen_edge(self):
        self.backfill_then_catch_up()
        self.first_live_row()
        self.at(660.0)
        self.engine._update_duration()
        self.assertGreater(self.engine._duration, 650.0)
        self.capture.capturing = False
        self.at(700.0)
        self.engine._update_duration()
        self.assertEqual(self.engine._duration, 601.0)
        self.at(760.0)
        self.engine._update_duration()
        self.assertEqual(self.engine._duration, 601.0)

    def test_engine_never_attached_to_a_capture_uses_the_data_edge(self):
        self.engine._capture_attached = False
        self.capture.capturing = False
        self.rows(0, 1000, 2000)
        self.at(900.0)
        self.assertEqual(self.engine._live_edge_ms(), 2000)


class ReferenceIsTakenAfterCatchingUp(_LiveHarness):
    """Reference is taken after catching up."""

    def test_backfill_rows_do_not_set_the_reference(self):
        self.rows(*range(0, 600_001, 1000))
        self.at(605.0)
        self.assertEqual(self.engine._live_edge_ms(), 600_000)
        self.rows(601_000)
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 601_000)
        self.assertIsNone(self.engine._live_ref_mono)

    def test_caught_up_without_a_new_row_keeps_the_data_edge(self):
        self.backfill_then_catch_up()
        self.at(640.0)
        self.assertEqual(self.engine._live_edge_ms(), 600_000)

    def _seek_then_row(self, target_s):
        from app.processing.clock import PlaybackClock
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        self.engine._clock = PlaybackClock(T0)
        self.at(620.0)
        self.engine._duration = 620.0 - r_s
        asyncio.run(self.engine._seek(target_s))
        self.at(621.0)
        self.rows(610_000)
        self.engine._live_edge_ms()
        self.at(630.0)
        return r_s

    def test_backward_seek_keeps_the_reference(self):
        r_s = self._seek_then_row(100.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((630.0 - r_s) * 1000)))

    def test_seek_to_the_live_edge_re_derives_the_reference(self):
        self._seek_then_row(10_000.0)
        self.assertEqual(self.engine._live_edge_ms(), 619_000)

    def test_stream_resuming_after_going_stale_keeps_the_reference(self):
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        self.at(650.0)
        self.engine._live_edge_ms()
        self.assertFalse(self.engine._data_live)
        self.at(651.0)
        self.rows(630_000)
        self.engine._live_edge_ms()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - r_s) * 1000)))

    def test_seek_exactly_to_the_ceiling_re_derives_the_reference(self):
        self._seek_then_row(614.5)
        self.assertEqual(self.engine._live_edge_ms(), 619_000)

    def test_seek_one_and_a_half_seconds_behind_the_ceiling_re_derives_the_reference(self):
        self._seek_then_row(613.0)
        self.assertEqual(self.engine._live_edge_ms(), 619_000)

    def test_seek_two_and_a_half_seconds_behind_the_ceiling_keeps_the_reference(self):
        r_s = self._seek_then_row(612.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((630.0 - r_s) * 1000)))

    def test_go_live_seek_before_the_capture_caught_up_does_not_arm_the_reference(self):
        from app.processing.clock import PlaybackClock
        self.rows(*range(0, 600_001, 1000))
        self.at(605.0)
        self.engine._live_edge_ms()
        self.engine._clock = PlaybackClock(T0)
        self.engine._duration = 600.0
        asyncio.run(self.engine._seek(600.0))
        self.at(606.0)
        self.rows(601_000)
        self.engine._live_edge_ms()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 601_000)
        self.assertIsNone(self.engine._ref_arm_rowid)

    def test_a_new_caught_up_generation_re_derives_the_reference(self):
        self.backfill_then_catch_up()
        self.first_live_row()
        self.at(620.0)
        self.capture.generation = 2
        self.engine._live_edge_ms()
        self.at(621.0)
        self.rows(612_000)
        self.engine._live_edge_ms()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 691_000)


class ReferenceIsMonotonic(_LiveHarness):
    """Reference is monotonic."""

    def test_a_forward_wall_clock_step_does_not_move_the_ceiling(self):
        self.backfill_then_catch_up()
        r_s = self.first_live_row()
        self.at(700.0)
        before = self.engine._live_edge_ms()
        self.wall_step_s = 3600.0
        self.assertEqual(self.engine._live_edge_ms(), before)
        self.assertEqual(before, int(round((700.0 - r_s) * 1000)))

    def test_a_backward_wall_clock_step_does_not_move_the_ceiling(self):
        self.backfill_then_catch_up()
        self.first_live_row()
        self.at(700.0)
        before = self.engine._live_edge_ms()
        self.wall_step_s = -3600.0
        self.assertEqual(self.engine._live_edge_ms(), before)

    def test_a_row_arriving_after_a_wall_clock_step_still_gives_the_right_reference(self):
        self.backfill_then_catch_up()
        self.wall_step_s = 3600.0
        self.at(606.5)
        self.rows(601_000)
        self.engine._live_edge_ms()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((700.0 - 5.5) * 1000)))


class ArmedReferenceQueryIsCheap(_LiveHarness):
    """Armed reference query is cheap."""

    def test_probe_for_rows_above_the_arm_does_not_use_the_offset_index(self):
        self.rows(*range(0, 600_001, 1000))
        statements = []
        self.db._conn.set_trace_callback(statements.append)
        self.at(604.0)
        self.engine._live_edge_ms()
        self.at(605.0)
        self.capture.generation = 1
        self.engine._live_edge_ms()
        self.at(606.0)
        self.engine._live_edge_ms()
        self.db._conn.set_trace_callback(None)
        probes = [sql for sql in statements if "MAX(offset_ms)" in sql and "rowid >" in sql]
        for sql in probes:
            plan = " ".join(str(r[3]) for r in self.db._conn.execute("EXPLAIN QUERY PLAN " + sql))
            self.assertNotIn("idx_msg_offset", plan, sql)

    def test_armed_probe_on_a_large_database_is_fast(self):
        self.db._conn.executemany(
            "INSERT INTO messages (offset_ms, topic, data) VALUES (?, 'heartbeat', '{}')",
            ((i,) for i in range(300_000)))
        self.db._conn.commit()
        self.at(604.0)
        self.engine._live_edge_ms()
        self.at(605.0)
        self.capture.generation = 1
        self.engine._live_edge_ms()
        t0 = time.perf_counter()
        for _ in range(20):
            self.engine._live_edge_ms()
        per_call_ms = (time.perf_counter() - t0) * 1000 / 20
        self.assertLess(per_call_ms, 20.0)


class _IdlePreProcessor:
    failed = False

    def __init__(self, *args, **kwargs):
        pass

    async def run(self, **kwargs):
        await asyncio.sleep(3600)

    async def stop(self):
        return None

    def close(self):
        return None


class StartAttachesToTheCapture(unittest.IsolatedAsyncioTestCase):
    """Start attaches to the capture."""

    async def _start(self, capturing, live):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        path = root / "cache" / "2026" / "2026-09-06_Monza" / "Practice1"
        path.mkdir(parents=True)
        self.capture = _FakeCapture()
        self.capture.capturing = capturing
        engine = SessionEngine(path, "2026_2026-09-06_Monza_Practice1",
                               session_type="practice", live=live)
        engine._load_audio_info = mock.AsyncMock()
        engine._live_rates_loop = mock.AsyncMock()
        for p in (
            mock.patch("app.processing.session.live_capture", self.capture),
            mock.patch("app.processing.session.SessionPreProcessor", _IdlePreProcessor),
            mock.patch("app.processing.database.transient_db_path", return_value=root / "s.db"),
        ):
            p.start()
            self.addCleanup(p.stop)
        await engine.start()
        self.addAsyncCleanup(engine.stop)
        return engine

    async def test_start_while_capturing_attaches_and_the_freeze_follows_the_capture(self):
        engine = await self._start(capturing=True, live=False)
        self.assertTrue(engine._capture_attached)
        self.assertTrue(engine._live)
        engine._db.save_messages([(ms, "heartbeat", "{}") for ms in range(0, 601_000, 1000)])
        engine._audio_edge_offset = lambda: None
        engine._live_ref_mono = time.monotonic() - 700.0
        self.assertGreater(engine._live_edge_ms(), 600_000)
        self.capture.capturing = False
        self.assertEqual(engine._live_edge_ms(), 600_000)

    async def test_start_without_a_capture_does_not_attach(self):
        engine = await self._start(capturing=False, live=True)
        self.assertFalse(engine._capture_attached)


class _SpyPreProcessor:
    runs = []
    started = None

    def __init__(self, session_path, session_type, *, scheduled_start_utc=None):
        self.session_path = session_path

    async def run(self, tail_follow=False, on_caught_up=None, **kwargs):
        type(self).runs.append({"tail_follow": tail_follow, "on_caught_up": on_caught_up})
        if on_caught_up is not None:
            on_caught_up()
        if type(self).started is not None:
            type(self).started.set()

    async def stop(self):
        return None

    def close(self):
        return None


class _FakeClient:
    def __init__(self, queue):
        self.queue = queue
        self.message_count = 0
        self.is_alive = True

    def start(self, loop):
        return self.queue

    def stop(self):
        return None


class CaptureWiresCaughtUp(unittest.IsolatedAsyncioTestCase):
    """Capture wires caught up."""

    async def _run(self, messages):
        root = Path(tempfile.mkdtemp())
        cache_path = root / "2026" / "2026-09-06_Monza" / "Practice1"
        cache_path.mkdir(parents=True)
        (cache_path / "live.jsonl").write_text(json.dumps(
            {"Type": "SessionInfo", "DateTime": "2026-09-04T10:17:00.000Z", "Json": {}}) + "\n")
        service = LiveCaptureService(cache_dir=str(root))
        service._start_audio = lambda *a, **k: None
        service._captures["s"] = {"status": CaptureStatus.CONNECTING, "cache_path": cache_path,
                                  "message_count": 0, "error": None, "session_type": "practice"}
        queue = asyncio.Queue()
        for m in messages:
            queue.put_nowait(m)
        queue.put_nowait({"type": "status", "status": "disconnected"})
        _SpyPreProcessor.runs = []
        _SpyPreProcessor.started = asyncio.Event()
        self.assertEqual(service.caught_up_generation(cache_path), 0)
        with mock.patch.object(live_capture_module, "F1SignalRClient",
                               lambda cache_path, timeout, is_race=None, scheduled_window=None: _FakeClient(queue)), \
                mock.patch.object(live_capture_module, "SessionPreProcessor", _SpyPreProcessor):
            async with asyncio.timeout(5.0):
                await service._capture_loop("s", cache_path)
        return service, cache_path

    async def test_session_info_path_wires_on_caught_up(self):
        service, path = await self._run([{"type": "timing", "topic": "SessionInfo", "data": {}}])
        async with asyncio.timeout(5.0):
            await _SpyPreProcessor.started.wait()
        self.assertEqual(len(_SpyPreProcessor.runs), 1)
        self.assertTrue(_SpyPreProcessor.runs[0]["tail_follow"])
        self.assertIsNotNone(_SpyPreProcessor.runs[0]["on_caught_up"])
        self.assertEqual(service.caught_up_generation(path), 1)

    async def test_fallback_path_wires_on_caught_up(self):
        service, path = await self._run([{"type": "timing", "topic": "Heartbeat", "data": {}}])
        async with asyncio.timeout(5.0):
            await _SpyPreProcessor.started.wait()
        self.assertEqual(len(_SpyPreProcessor.runs), 1)
        self.assertIsNotNone(_SpyPreProcessor.runs[0]["on_caught_up"])
        self.assertEqual(service.caught_up_generation(path), 1)


if __name__ == "__main__":
    unittest.main()
