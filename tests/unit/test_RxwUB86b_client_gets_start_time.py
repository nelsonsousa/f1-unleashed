import asyncio
import json
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.processing.database import SessionDatabase
from app.processing.session import SessionEngine

START = datetime(2026, 9, 4, 10, 17, 0, tzinfo=timezone.utc)
ANNOUNCE_LIMIT_S = 2.5


class _WS:
    def __init__(self):
        self.frames = []

    async def send_text(self, text):
        self.frames.append(json.loads(text))

    async def close(self):
        return None

    def topics(self):
        return [f["topic"] for f in self.frames]

    def full_with_start(self):
        return [f for f in self.frames if f["topic"] == "state:full" and f["data"]["startTime"]]


class _EngineHarness(unittest.IsolatedAsyncioTestCase):
    live = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        session_path = root / "cache" / "2026" / "2026-09-06_Monza" / "Practice1"
        session_path.mkdir(parents=True)
        self.db = SessionDatabase(session_path, db_path=root / "s.db")
        self.db.open()
        self.addCleanup(self.db.close)
        self.engine = SessionEngine(session_path, "2026_2026-09-06_Monza_Practice1",
                                    session_type="practice", live=self.live)
        self.engine._db = self.db
        self.engine._running = True
        self.engine._baseline_ready.set()
        self.engine._audio_edge_offset = lambda: None

    async def asyncTearDown(self):
        self.engine._running = False
        task = self.engine._duration_task
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        for t in list(self.engine._bg_tasks):
            t.cancel()
        for t in list(self.engine._bg_tasks):
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        pb = self.engine._playback_task
        if pb is not None and not pb.done():
            pb.cancel()
            try:
                await pb
            except (asyncio.CancelledError, Exception):
                pass

    def write_first_rows(self, last_offset_ms=5000):
        self.db.set_meta("start_time", START.isoformat())
        rows = [(0, "sessionInfo", json.dumps({"Name": "Practice 1"})),
                (0, "weatherData", json.dumps({"AirTemp": "20"}))]
        rows += [(ms, "heartbeat", json.dumps({"ms": ms})) for ms in range(1000, last_offset_ms + 1, 1000)]
        self.db.save_messages(rows)

    async def wait_for_announce(self, ws):
        deadline = time.monotonic() + ANNOUNCE_LIMIT_S
        while time.monotonic() < deadline:
            if ws.full_with_start() and "state:restore-done" in ws.topics():
                return
            await asyncio.sleep(0.05)

    async def connect_before_the_clock_then_write_rows(self):
        ws = _WS()
        await self.engine.add_client(ws)
        self.assertEqual(ws.frames[0]["topic"], "state:full")
        self.assertIsNone(ws.frames[0]["data"]["startTime"])
        self.engine._duration_task = asyncio.create_task(self.engine._track_duration())
        self.write_first_rows()
        t0 = time.monotonic()
        await self.wait_for_announce(ws)
        return ws, time.monotonic() - t0


class ReplayClientConnectedBeforeTheClockGetsStartTime(_EngineHarness):
    """Replay client connected before the clock gets start time."""

    async def test_start_time_restore_and_duration_arrive_once_the_clock_exists(self):
        ws, elapsed = await self.connect_before_the_clock_then_write_rows()
        fulls = ws.full_with_start()
        self.assertEqual(len(fulls), 1, ws.topics())
        self.assertLess(elapsed, ANNOUNCE_LIMIT_S)
        self.assertEqual(fulls[0]["data"]["startTime"], START.isoformat())
        topics = ws.topics()
        full_at = ws.frames.index(fulls[0])
        self.assertIn("state:restore", topics[full_at:])
        restore = [f for f in ws.frames if f["topic"] == "state:restore"]
        self.assertEqual(len(restore), 1)
        self.assertIn("sessionInfo", [m["topic"] for m in restore[0]["data"]])
        durations = [f["data"]["duration"] for f in ws.frames
                     if f["topic"] in ("state:full", "state:stream-progress", "state:clock")]
        self.assertGreater(max(durations), 0)

    async def test_announce_is_not_repeated_on_later_ticks(self):
        ws, _ = await self.connect_before_the_clock_then_write_rows()
        await asyncio.sleep(1.3)
        self.assertEqual(len(ws.full_with_start()), 1)
        self.assertEqual(ws.topics().count("state:restore"), 1)

    async def test_client_connecting_after_the_clock_gets_the_ordinary_sequence_only(self):
        self.write_first_rows()
        self.engine._duration_task = asyncio.create_task(self.engine._track_duration())
        ws = _WS()
        await self.engine.add_client(ws)
        await asyncio.sleep(1.3)
        self.assertEqual(len([t for t in ws.topics() if t == "state:full"]), 1)
        self.assertEqual(ws.topics().count("state:restore"), 1)

    async def test_client_waiting_for_the_baseline_when_the_clock_appears_gets_one_start_time(self):
        self.engine._baseline_ready.clear()
        ws = _WS()
        self.engine._duration_task = asyncio.create_task(self.engine._track_duration())
        adding = asyncio.create_task(self.engine.add_client(ws))
        await asyncio.sleep(0.1)
        self.write_first_rows()
        await asyncio.sleep(1.3)
        self.engine._baseline_ready.set()
        await adding
        await asyncio.sleep(1.2)
        self.assertEqual(len(ws.full_with_start()), 1, ws.topics())
        self.assertEqual(ws.topics().count("state:restore"), 1)

    async def test_disconnected_client_is_not_announced(self):
        ws = _WS()
        cid = await self.engine.add_client(ws)
        self.engine.remove_client(cid)
        self.engine._duration_task = asyncio.create_task(self.engine._track_duration())
        self.write_first_rows()
        await asyncio.sleep(1.3)
        self.assertEqual(ws.full_with_start(), [])

    async def test_pending_play_starts_once_the_clock_exists(self):
        ws = _WS()
        await self.engine.add_client(ws)
        await self.engine.handle_command({"cmd": "play"})
        self.engine._duration_task = asyncio.create_task(self.engine._track_duration())
        self.write_first_rows()
        await self.wait_for_announce(ws)
        await asyncio.sleep(0.5)
        self.assertIn("state:clock", ws.topics())


class LiveClientConnectedBeforeTheFirstRowGetsStartTime(_EngineHarness):
    """Live client connected before the first row gets start time."""

    live = True

    async def test_live_client_gets_start_time_restore_and_lands_on_the_ceiling(self):
        ws, elapsed = await self.connect_before_the_clock_then_write_rows()
        fulls = ws.full_with_start()
        self.assertEqual(len(fulls), 1, ws.topics())
        self.assertLess(elapsed, ANNOUNCE_LIMIT_S)
        self.assertIn("state:restore", ws.topics())
        self.assertTrue(self.engine._initial_live_seek_done)
        self.assertGreater(fulls[0]["data"]["duration"], 0)
        restore = [f for f in ws.frames if f["topic"] == "state:restore"][0]
        self.assertEqual(restore["offset_ms"], int(self.engine._clock.offset_seconds * 1000))


if __name__ == "__main__":
    unittest.main()


class EngineEdgeCases(_EngineHarness):
    """Engine edge cases."""

    async def test_announce_with_only_departed_clients_sends_nothing(self):
        self.engine._awaiting_clock.add(42)
        await self.engine._announce_clock()
        self.assertEqual(self.engine._awaiting_clock, set())
        self.assertFalse(self.engine._initial_live_seek_done)

    def test_scrubber_events_without_a_database_is_empty(self):
        self.engine._db = None
        self.assertEqual(self.engine._scrubber_events(), [])

    def test_update_duration_never_lowers_a_replay_duration(self):
        self.write_first_rows(last_offset_ms=5000)
        self.engine._duration = 9.0
        self.engine._update_duration()
        self.assertEqual(self.engine._duration, 9.0)
        self.engine._duration = 1.0
        self.engine._update_duration()
        self.assertEqual(self.engine._duration, 5.0)

    def test_update_duration_without_rows_keeps_the_duration(self):
        self.engine._duration = 3.0
        self.engine._update_duration()
        self.assertEqual(self.engine._duration, 3.0)


class LiveSeekWithoutData(_EngineHarness):
    live = True

    def test_initial_live_seek_without_rows_keeps_the_offset_and_is_done(self):
        from app.processing.clock import PlaybackClock
        self.engine._clock = PlaybackClock(START)
        self.engine._initial_live_seek()
        self.assertTrue(self.engine._initial_live_seek_done)
        self.assertEqual(self.engine._clock.offset_seconds, 0.0)
        self.assertEqual(self.engine._duration, 0.0)


class ReplayClientsGetRowsWrittenBehindThePlayhead(_EngineHarness):
    """Replay clients get rows written behind the playhead."""

    async def _connected_and_playing(self):
        from unittest import mock
        self.write_first_rows(last_offset_ms=20_000)
        ws = _WS()
        await self.engine.add_client(ws)
        self.engine._duration = 20.0
        self.engine._clock.seek_to_offset(10.0)
        self.engine._last_offset_ms = 10_000
        self.mono = [1_000_000.0]
        self.ticks = 0
        self.hooks = {}
        self._mono_patch = mock.patch("time.monotonic", side_effect=lambda: self.mono[0])
        self._mono_patch.start()
        self.addCleanup(self._mono_patch.stop)
        self.engine._clock.play()
        return ws

    async def _drive(self, n_ticks):
        from unittest import mock

        async def fake_sleep(duration):
            self.mono[0] += duration
            self.ticks += 1
            hook = self.hooks.get(self.ticks)
            if hook:
                hook()
            if self.ticks >= n_ticks:
                self.engine._running = False

        with mock.patch("app.processing.session.asyncio.sleep", side_effect=fake_sleep):
            await self.engine._playback_loop()

    def late(self, ws, topic="trackCalibration"):
        return [f for f in ws.frames if f["topic"] == topic]

    async def test_add_client_during_preprocessing_marks_the_rows_already_seen(self):
        self.write_first_rows(last_offset_ms=20_000)
        await self.engine.add_client(_WS())
        self.assertEqual(self.engine._last_live_rowid, self.db.get_max_rowid())
        self.assertGreater(self.engine._last_live_rowid, 0)

    async def test_a_row_stamped_behind_the_playhead_reaches_the_client_once(self):
        ws = await self._connected_and_playing()
        self.db.save_messages([(4000, "trackCalibration", json.dumps({"fit": 1}))])
        await self._drive(4)
        frames = self.late(ws)
        self.assertEqual(len(frames), 1, ws.topics())
        self.assertEqual(frames[0]["offset_ms"], 4000)
        self.assertEqual(frames[0]["data"], {"fit": 1})

    async def test_rows_already_in_the_restore_are_not_sent_again(self):
        ws = await self._connected_and_playing()
        await self._drive(3)
        sent_offsets = [f.get("offset_ms") for f in self.late(ws, "heartbeat")]
        self.assertNotIn(4000, sent_offsets)
        self.assertNotIn(3000, sent_offsets)

    async def test_one_last_scan_after_pre_processing_ends_then_none(self):
        ws = await self._connected_and_playing()

        def finish_with_a_final_row():
            self.db.save_messages([(2000, "trackCalibration", json.dumps({"fit": "last"}))])
            self.engine._preprocess_done.set()

        def row_after_completion():
            self.db.save_messages([(3000, "trackCalibration", json.dumps({"fit": "after"}))])

        self.hooks = {1: finish_with_a_final_row, 3: row_after_completion}
        await self._drive(5)
        self.assertEqual([f["data"] for f in self.late(ws)], [{"fit": "last"}])

    async def test_completed_replay_never_scans_for_late_rows(self):
        self.engine._preprocess_done.set()
        ws = await self._connected_and_playing()
        self.db.save_messages([(4000, "trackCalibration", json.dumps({"fit": 1}))])
        await self._drive(3)
        self.assertEqual(self.late(ws), [])

    @staticmethod
    def rows_sent(ws):
        out = []
        for f in ws.frames:
            if f["topic"] == "batch":
                out.extend(f["data"])
            elif not f["topic"].startswith("state:"):
                out.append(f)
        return out

    async def test_completed_replay_does_not_resend_rows_behind_the_playhead_on_its_first_tick(self):
        self.engine._preprocess_done.set()
        ws = await self._connected_and_playing()
        self.db.save_messages([(4000, "trackCalibration", json.dumps({"fit": 1}))])
        await self._drive(3)
        self.assertEqual([r for r in self.rows_sent(ws) if r["offset_ms"] <= 10_000], [])

    async def test_a_second_client_does_not_move_the_mark_past_rows_the_first_client_has_not_received(self):
        ws = await self._connected_and_playing()
        self.db.save_messages([(4000, "trackCalibration", json.dumps({"fit": 1}))])
        await self.engine.add_client(_WS())
        await self._drive(4)
        self.assertEqual(len(self.late(ws)), 1, ws.topics())

    async def test_a_row_inside_the_next_playback_window_is_sent_once_not_by_both_scans(self):
        ws = await self._connected_and_playing()
        self.hooks = {1: lambda: self.db.save_messages(
            [(10_100, "trackCalibration", json.dumps({"fit": 2}))])}
        await self._drive(4)
        self.assertEqual([r["offset_ms"] for r in self.rows_sent(ws) if r["offset_ms"] == 10_100], [10_100])
