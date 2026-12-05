import json
import logging
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from app.processing import preprocessor as pre_module
from app.processing import session as session_module
from app.processing.preprocessor import SessionPreProcessor
from app.processing.stream_normalizer import StreamNormalizer
from app.services import audio_pdt_tracker, live_capture as live_module, signalr_client as signalr_module
from tests.test_1086_capture_lifecycle import CaptureBase

VERBOSE = 15
SECRET = "SECRETPAYLOAD"


class Recorder(logging.Handler):
    def __init__(self):
        super().__init__(1)
        self.records = []

    def emit(self, record):
        self.records.append(record)

    def text(self, level=None):
        return [r.getMessage() for r in self.records if level is None or r.levelno == level]


class Capture:
    def __init__(self, module, level):
        self.logger = module.logger
        self.level = level

    def __enter__(self):
        self.saved = self.logger.level
        self.handler = Recorder()
        self.logger.setLevel(self.level)
        self.logger.addHandler(self.handler)
        return self.handler

    def __exit__(self, *exc):
        self.logger.removeHandler(self.handler)
        self.logger.setLevel(self.saved)


class FakeTime:
    def __init__(self, step=0.0):
        self.now = 1000.0
        self.step = step

    def monotonic(self):
        self.now += self.step
        return self.now


def below_info(handler):
    return [r for r in handler.records if r.levelno < logging.INFO]


class PreprocessorLogging(unittest.IsolatedAsyncioTestCase):
    MESSAGES = 600

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Practice"
        self.sess.mkdir(parents=True)
        start = datetime(2026, 7, 18, 10, 0, 0)

        def line(kind, seconds, data):
            stamp = (start + timedelta(seconds=seconds)).isoformat() + "Z"
            return json.dumps({"Type": kind, "DateTime": stamp, "Json": data})

        lines = [line("SessionInfo", 0, {"Key": 11330, "Type": "Practice", "Name": "Practice 1"}),
                 line("DriverList", 1, {"1": {"RacingNumber": "1", "Tla": "AAA"}})]
        lines += [line("TrackStatus", 2 + i / 10, {"Status": str(1 + i % 2), "Message": SECRET})
                  for i in range(self.MESSAGES)]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    def make(self, db):
        with mock.patch("app.processing.database.transient_db_path", return_value=self.root / db):
            return SessionPreProcessor(self.sess, "Practice")

    async def run_session(self, level, db="session.db"):
        pre = self.make(db)
        try:
            with Capture(pre_module, level) as handler, \
                    mock.patch.object(pre_module, "run_end_of_session_analysis", mock.AsyncMock()):
                await pre.run()
        finally:
            pre.close()
        return handler

    async def test_normal_writes_nothing_new(self):
        handler = await self.run_session(logging.INFO)
        self.assertEqual(below_info(handler), [])

    async def test_verbose_shows_gate_and_flush_decisions_not_per_message(self):
        handler = await self.run_session(VERBOSE)
        lines = handler.text(VERBOSE)
        self.assertTrue(any(l.startswith("Baseline gate:") for l in lines), lines)
        self.assertTrue(any(l.startswith("Flush decisions") for l in lines), lines)
        self.assertTrue(any("session end" in l for l in lines), lines)
        self.assertEqual(handler.text(logging.DEBUG), [])
        self.assertLess(len(lines), 60)
        self.assertFalse(any(SECRET in l for l in handler.text()))

    async def test_debug_shows_rate_and_queue_depth_at_most_once_per_second(self):
        handler = await self.run_session(logging.DEBUG)
        rates = [l for l in handler.text(logging.DEBUG) if l.startswith("Pre-processing rate:")]
        self.assertTrue(rates and "queue depth" in rates[0], handler.text())
        self.assertLessEqual(len(rates), 3)
        self.assertTrue(any(l.startswith("Processor output rows") for l in handler.text(logging.DEBUG)))
        self.assertFalse(any(SECRET in l for l in handler.text()))

    async def test_debug_summary_repeats_after_a_second(self):
        clock = FakeTime(step=0.6)
        with mock.patch.object(pre_module.time, "monotonic", clock.monotonic):
            handler = await self.run_session(logging.DEBUG)
        rates = [l for l in handler.text(logging.DEBUG) if l.startswith("Pre-processing rate:")]
        self.assertGreater(len(rates), 3)

    async def test_messages_dropped_by_the_gate_are_counted_at_verbose_only(self):
        for level, expected in ((VERBOSE, True), (logging.INFO, False)):
            original = SessionPreProcessor._filter_message

            def drop_track_status(pre, msg):
                return None if msg.topic == "TrackStatus" else original(pre, msg)

            with mock.patch.object(SessionPreProcessor, "_filter_message", drop_track_status):
                handler = await self.run_session(level, f"d{level}.db")
            self.assertEqual(any(f"{self.MESSAGES} messages dropped by the gate" in l for l in handler.text()),
                             expected, handler.text())

    async def test_pending_processor_work_is_a_verbose_state_change(self):
        class Waiter:
            def __init__(self):
                self.pending_work = True

            async def wait_pending(self):
                self.pending_work = False

        original = SessionPreProcessor._init_processors

        def init(pre):
            original(pre)
            pre._waiting = [Waiter()]

        for level, expected in ((VERBOSE, 2), (logging.INFO, 0)):
            with mock.patch.object(SessionPreProcessor, "_init_processors", init):
                handler = await self.run_session(level, f"w{level}.db")
            lines = [l for l in handler.text() if l.startswith("Processor Waiter")]
            self.assertEqual(len(lines), expected, lines)

    async def test_caught_up_and_backstop_flushes_are_verbose_decisions(self):
        for level, expected in ((VERBOSE, True), (logging.INFO, False)):
            pre = self.make(f"b{level}.db")
            try:
                pre._db.open()
                pre._running = True
                pre._start_time = datetime(2026, 7, 18, 10, 0, 0)

                def released(norm):
                    pre._running = False
                    return ["m"]

                with Capture(pre_module, level) as handler, \
                        mock.patch.object(StreamNormalizer, "poll_wall_clock_backstop", released), \
                        mock.patch.object(pre_module.asyncio, "sleep", mock.AsyncMock()), \
                        mock.patch.object(pre, "_emit_flushed_message", return_value=None):
                    await pre._wall_clock_backstop_loop()
                    pre._log_caught_up()
                self.assertEqual(any("backstop released 1" in l for l in handler.text()), expected)
                self.assertEqual(any("caught up" in l for l in handler.text()), expected)
            finally:
                pre.close()


def engine():
    eng = session_module.SessionEngine(Path("/nonexistent/2026/a/b"), "2026_a_b", "practice")
    eng._db = mock.Mock()
    eng._db.get_max_rowid.return_value = 1
    eng._db.get_state_at.return_value = {"t1": {"data": SECRET, "offset_ms": 1},
                                         "t2": {"data": 2, "offset_ms": 2}}
    eng._db.list_lap_telemetry.return_value = []
    eng._db.get_topic_history.return_value = []
    eng._db.get_topic_prefix_history.return_value = []
    eng._db._conn.execute.return_value.fetchall.return_value = []
    eng._clock = mock.Mock(state=None, offset_seconds=5.0, speed=1.0)
    eng._duration = 100.0
    return eng


class SessionLogging(unittest.IsolatedAsyncioTestCase):
    async def test_seek_lines_per_level(self):
        for level, verbose, debug in ((logging.INFO, 0, 0), (VERBOSE, 1, 0), (logging.DEBUG, 1, 1)):
            eng = engine()
            with Capture(session_module, level) as handler:
                await eng._seek(42.0)
            seek = [l for l in handler.text(VERBOSE) if l.startswith("Seek ")]
            stages = [l for l in handler.text(logging.DEBUG) if l.startswith("Seek ")]
            self.assertEqual((len(seek), len(stages)), (verbose, debug), handler.text())
            if verbose:
                self.assertIn("target 42.000 s", seek[0])
                self.assertIn("2 state rows", seek[0])
                self.assertRegex(seek[0], r"took \d+ ms")
            if debug:
                for stage in ("stop=", "query=", "restore=", "extras=", "resume="):
                    self.assertIn(stage, stages[0])
            self.assertFalse(any(SECRET in l for l in handler.text()))

    async def test_client_restore_size_is_verbose(self):
        for level, expected in ((logging.INFO, 0), (VERBOSE, 1)):
            eng = engine()
            ws = mock.Mock(send_text=mock.AsyncMock())
            with Capture(session_module, level) as handler:
                await eng._send_restore(ws)
            lines = [l for l in handler.text(VERBOSE) if l.startswith("Restore for")]
            self.assertEqual(len(lines), expected, handler.text())
            if expected:
                self.assertIn("2 state rows", lines[0])

    async def test_send_failures_are_verbose_and_carry_no_payload(self):
        for level, expected in ((logging.INFO, 0), (VERBOSE, 2)):
            eng = engine()
            ws = mock.Mock(send_text=mock.AsyncMock(side_effect=RuntimeError(SECRET)))
            eng._clients = {7: ws}
            with Capture(session_module, level) as handler:
                await eng._broadcast({"topic": "x", "data": SECRET})
                await eng._send_to_client(ws, {"topic": "x", "data": SECRET})
            self.assertEqual(eng._clients, {})
            self.assertEqual(len([l for l in handler.text() if "RuntimeError" in l]), expected)
            self.assertFalse(any(SECRET in l for l in handler.text()))

    async def test_frames_per_second_is_a_debug_summary(self):
        for level, expected in ((VERBOSE, 0), (logging.DEBUG, 2)):
            eng = engine()
            eng._clients = {1: mock.Mock(send_text=mock.AsyncMock())}
            clock = FakeTime()
            with Capture(session_module, level) as handler, \
                    mock.patch.object(session_module.time, "monotonic", lambda: clock.now):
                for _ in range(150):
                    await eng._broadcast({"topic": "x"})
                    clock.now += 1 / 60
            frames = [l for l in handler.text() if "frames/s" in l]
            self.assertEqual(len(frames), expected, frames)


def client():
    return signalr_module.F1SignalRClient(cache_path=Path(tempfile.mkdtemp()))


class SignalRLogging(unittest.TestCase):
    def feed(self, level, step):
        clock = FakeTime()
        with Capture(signalr_module, level) as handler, \
                mock.patch.object(signalr_module.time, "monotonic", lambda: clock.now):
            c = client()
            for i in range(100):
                c._on_message(["TimingData" if i % 4 else "Heartbeat", {"v": SECRET}])
                clock.now += step
        self.assertFalse(any(SECRET in l for l in handler.text()))
        return handler

    def test_normal_has_nothing_per_message(self):
        self.assertEqual(self.feed(logging.INFO, 1.0).records, [])

    def test_verbose_names_each_topic_once(self):
        handler = self.feed(VERBOSE, 1.0)
        self.assertEqual(handler.text(), ["SignalR first message on topic Heartbeat",
                                          "SignalR first message on topic TimingData"])

    def test_debug_counts_per_topic_every_ten_seconds(self):
        handler = self.feed(logging.DEBUG, 0.25)
        counts = [l for l in handler.text(logging.DEBUG) if l.startswith("SignalR messages per topic")]
        self.assertEqual(len(counts), 2, handler.text())
        self.assertIn("TimingData=", counts[0])
        self.assertIn("Heartbeat=", counts[0])

    def test_reconnect_decision_to_stop_is_verbose(self):
        for level, expected in ((logging.INFO, 0), (VERBOSE, 1)):
            c = client()
            c._is_running = True
            with Capture(signalr_module, level) as handler, \
                    mock.patch.object(c, "_connect_and_serve", return_value="idle"):
                c._run_connection()
            lines = [l for l in handler.text() if "not reconnecting (reason=idle)" in l]
            self.assertEqual(len(lines), expected, handler.text())


class CaptureLoopLogging(CaptureBase):
    async def test_session_info_type_change_is_verbose_and_summary_is_debug(self):
        with Capture(live_module, logging.DEBUG) as handler, \
                mock.patch.object(self.service, "_schedule_audio_start"):
            await self.start_loop()
            self.queue.put_nowait({"type": "timing", "topic": "SessionInfo", "data": {"Type": "Qualifying"}})
            await self.until(lambda: self.service._captures["s"]["session_type"] == "Qualifying", "type change")
        self.assertIn("Capture s: session type race -> Qualifying", handler.text(VERBOSE))
        self.assertIsNotNone(self.service._summary_mark)


class LiveCaptureLogging(unittest.TestCase):
    def test_capture_summary_is_debug_and_every_ten_seconds(self):
        for level, expected in ((VERBOSE, 0), (logging.DEBUG, 2)):
            service = live_module.LiveCaptureService(cache_dir=tempfile.mkdtemp())
            clock = FakeTime()
            with Capture(live_module, level) as handler, \
                    mock.patch.object(live_module.time, "monotonic", lambda: clock.now):
                for i in range(100):
                    service._log_capture_summary("sid", i, 3)
                    clock.now += 0.25
            lines = [l for l in handler.text() if l.startswith("Capture sid:")]
            self.assertEqual(len(lines), expected, handler.text())

    def test_state_changes_are_verbose(self):
        for level, expected in ((logging.INFO, 0), (VERBOSE, 2)):
            service = live_module.LiveCaptureService(cache_dir=tempfile.mkdtemp())
            capture = {"session_type": "practice"}
            with Capture(live_module, level) as handler:
                service._set_session_type("sid", capture, "Race")
                service._set_session_type("sid", capture, "Race")
                service._mark_replaying(Path("/x"))
            self.assertEqual(capture["session_type"], "Race")
            self.assertEqual(len(handler.records), expected, handler.text())

    def test_debug_lines_do_not_carry_command_lines_or_urls(self):
        url = "https://host/a.m3u8?token=" + SECRET
        with Capture(live_module, logging.DEBUG) as handler, \
                mock.patch.object(subprocess, "check_output",
                                  return_value=f"{SECRET} /c/ ffmpeg {url}\n"):
            live_module.kill_orphan_ffmpeg("/c")
        self.assertTrue(handler.records)
        self.assertFalse(any(SECRET in l for l in handler.text()))

        tracker = audio_pdt_tracker.PdtTracker.__new__(audio_pdt_tracker.PdtTracker)
        tracker.cache_path = Path("/x")
        tracker.master_url = url
        tracker._stop_evt = mock.Mock()
        tracker._stop_evt.is_set.side_effect = [False, False, True]
        tracker._stop_evt.wait.return_value = False
        tracker._anchored = False
        tracker._last_success_ts = 10 ** 12
        tracker._resolve_sub_playlist = lambda: url
        boom = audio_pdt_tracker.requests.ConnectionError(url)
        with Capture(audio_pdt_tracker, logging.DEBUG) as handler, \
                mock.patch.object(audio_pdt_tracker.requests, "get", side_effect=boom):
            tracker.run()
        failed = [l for l in handler.text() if "playlist fetch failed" in l]
        self.assertEqual(len(failed), 1, handler.text())
        self.assertNotIn(SECRET, failed[0])


if __name__ == "__main__":
    unittest.main()
