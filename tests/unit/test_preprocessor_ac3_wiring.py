import asyncio
import base64
import json
import tempfile
import unittest
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor
from app.processing.stream_normalizer import NormalizedMessage


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _compress(payload: dict) -> str:
    raw = json.dumps(payload).encode("utf-8")
    co = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
    compressed = co.compress(raw) + co.flush()
    return base64.b64encode(compressed).decode("ascii")


def _car_data_z(ts: str, num: str = "1", speed: int = 200) -> str:
    return _compress({"Entries": [{"Utc": ts, "Cars": {num: {"Channels": {"2": speed}}}}]})


class _Harness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Practice"
        self.sess.mkdir(parents=True)

    def _write_lines(self, lines: list[str]) -> None:
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    def _make(self) -> SessionPreProcessor:
        with mock.patch("app.processing.database.transient_db_path",
                         return_value=self.root / "session.db"):
            return SessionPreProcessor(self.sess, "Practice")


class FlushRunsBeforeFinalizeSession(_Harness):

    def setUp(self):
        super().setUp()
        si = {"Key": 11330, "Type": "Practice", "Name": "Practice 1"}
        base = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        lines = [
            json.dumps({"Type": "SessionInfo", "DateTime": _iso(base), "Json": si}),
            json.dumps({"Type": "Heartbeat", "DateTime": _iso(base + timedelta(seconds=1)), "Json": {}}),
        ]
        self._write_lines(lines)

    async def test_flush_releases_a_buffered_z_entry_no_watermark_ever_advanced_it(self):
        base = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        si = {"Key": 11330, "Type": "Practice", "Name": "Practice 1"}
        self._write_lines([
            json.dumps({"Type": "SessionInfo", "DateTime": _iso(base), "Json": si}),
            json.dumps({"Type": "CarData.z", "DateTime": _iso(base + timedelta(seconds=1)),
                        "Json": _car_data_z(_iso(base + timedelta(milliseconds=900)))}),
        ])
        p = self._make()
        try:
            emitted_topics = []
            orig_emit = p._bus.emit

            def _wrapped_emit(topic, data, ts):
                emitted_topics.append(topic)
                return orig_emit(topic, data, ts)

            p._bus.emit = _wrapped_emit
            await p.run()
            self.assertIn(
                "CarData.z", emitted_topics,
                "the sole buffered CarData.z entry must be released by the "
                "end-of-stream flush, not silently dropped",
            )
        finally:
            p._db.close()


class FlushIsSkippedIfNoMessageEverArrives(_Harness):

    async def test_no_flush_call_site_crash_when_no_message_ever_arrives(self):
        (self.sess / "live.jsonl").write_text("")
        p = self._make()
        try:
            await p.run()
            self.assertIsNone(p._start_time)
        finally:
            p._db.close()


class EmitFlushedMessage(_Harness):

    def setUp(self):
        super().setUp()
        self._write_lines([json.dumps({
            "Type": "SessionInfo", "DateTime": "2026-07-18T10:00:00.000Z",
            "Json": {"Key": 11330, "Type": "Practice", "Name": "Practice 1"},
        })])

    def test_message_dropped_by_filter_returns_none(self):
        p = self._make()
        try:
            p._cutoff = datetime(2026, 7, 18, 9, 0, 0, tzinfo=timezone.utc)
            stale = NormalizedMessage(
                topic="Heartbeat", data={}, envelope_ts=datetime(2026, 7, 18, 0, 0, 0, tzinfo=timezone.utc),
                utc_timestamp=datetime(2026, 7, 18, 0, 0, 0, tzinfo=timezone.utc), offset_ms=0,
            )
            self.assertIsNone(p._emit_flushed_message(stale))
        finally:
            p._db.close()

    def test_message_that_survives_filter_is_emitted_and_counted(self):
        p = self._make()
        try:
            before = p._message_count
            emitted = []
            p._bus.emit = lambda topic, data, ts: emitted.append((topic, data, ts))
            ts = datetime(2026, 7, 18, 10, 0, 5, tzinfo=timezone.utc)
            msg = NormalizedMessage(
                topic="Heartbeat", data={"n": 1}, envelope_ts=ts,
                utc_timestamp=ts, offset_ms=5000,
            )
            result = p._emit_flushed_message(msg)
            self.assertEqual(result, ts)
            self.assertEqual(p._message_count, before + 1)
            self.assertEqual(emitted, [("Heartbeat", {"n": 1}, ts)])
        finally:
            p._db.close()


class WallClockBackstopLoop(_Harness):

    def setUp(self):
        super().setUp()
        self._write_lines([json.dumps({
            "Type": "SessionInfo", "DateTime": "2026-07-18T10:00:00.000Z",
            "Json": {"Key": 11330, "Type": "Practice", "Name": "Practice 1"},
        })])

    async def test_loop_releases_backstop_entries_and_stops_when_not_running(self):
        p = self._make()
        try:
            p._running = True
            p._start_time = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
            ts = datetime(2026, 7, 18, 10, 0, 5, tzinfo=timezone.utc)
            call_count = {"n": 0}

            def _poll():
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return [NormalizedMessage(
                        topic="Heartbeat", data={"n": 1}, envelope_ts=ts,
                        utc_timestamp=ts, offset_ms=5000,
                    )]
                p._running = False
                return []

            p._normalizer.poll_wall_clock_backstop = _poll
            emitted = []
            p._bus.emit = lambda topic, data, ts_: emitted.append(topic)

            async def _fast_sleep(_seconds):
                return None

            with mock.patch("app.processing.preprocessor.asyncio.sleep", _fast_sleep):
                await p._wall_clock_backstop_loop()

            self.assertIn("Heartbeat", emitted)
            self.assertEqual(p._latest_backstop_ts, ts)
            self.assertGreaterEqual(call_count["n"], 2)
        finally:
            p._db.close()

    async def test_loop_logs_and_continues_on_poll_exception(self):
        p = self._make()
        try:
            p._running = True
            p._start_time = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
            call_count = {"n": 0}

            def _poll():
                call_count["n"] += 1
                if call_count["n"] == 1:
                    raise RuntimeError("boom")
                p._running = False
                return []

            p._normalizer.poll_wall_clock_backstop = _poll

            async def _fast_sleep(_seconds):
                return None

            with mock.patch("app.processing.preprocessor.asyncio.sleep", _fast_sleep):
                await p._wall_clock_backstop_loop()

            self.assertGreaterEqual(call_count["n"], 2)
        finally:
            p._db.close()

    async def test_loop_drops_released_entries_while_still_gated(self):
        p = self._make()
        try:
            p._running = True
            self.assertIsNone(p._start_time)
            ts = datetime(2026, 7, 18, 10, 0, 5, tzinfo=timezone.utc)
            call_count = {"n": 0}

            def _poll():
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return [NormalizedMessage(
                        topic="CarData.z", data={"n": 1}, envelope_ts=ts,
                        utc_timestamp=ts, offset_ms=5000,
                    )]
                p._running = False
                return []

            p._normalizer.poll_wall_clock_backstop = _poll
            emitted = []
            p._bus.emit = lambda topic, data, ts_: emitted.append(topic)

            async def _fast_sleep(_seconds):
                return None

            with mock.patch("app.processing.preprocessor.asyncio.sleep", _fast_sleep):
                await p._wall_clock_backstop_loop()

            self.assertEqual(
                emitted, [],
                "a backstop-released entry must be dropped, not emitted, "
                "while the session is still gated",
            )
            self.assertIsNone(
                p._latest_backstop_ts,
                "a dropped (gated) release must not advance the backstop "
                "timestamp watermark either",
            )
        finally:
            p._db.close()

    async def test_loop_second_later_message_wins_the_latest_backstop_ts_merge(self):
        p = self._make()
        try:
            p._running = True
            p._start_time = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
            ts1 = datetime(2026, 7, 18, 10, 0, 5, tzinfo=timezone.utc)
            ts2 = datetime(2026, 7, 18, 10, 0, 6, tzinfo=timezone.utc)
            ts3 = datetime(2026, 7, 18, 10, 0, 6, tzinfo=timezone.utc)
            call_count = {"n": 0}

            def _poll():
                call_count["n"] += 1
                if call_count["n"] == 1:
                    return [
                        NormalizedMessage(topic="Heartbeat", data={"n": 1},
                                          envelope_ts=ts1, utc_timestamp=ts1, offset_ms=5000),
                        NormalizedMessage(topic="Heartbeat", data={"n": 2},
                                          envelope_ts=ts2, utc_timestamp=ts2, offset_ms=6000),
                        NormalizedMessage(topic="Heartbeat", data={"n": 3},
                                          envelope_ts=ts3, utc_timestamp=ts3, offset_ms=6000),
                    ]
                p._running = False
                return []

            p._normalizer.poll_wall_clock_backstop = _poll
            emitted = []
            p._bus.emit = lambda topic, data, ts_: emitted.append(topic)

            async def _fast_sleep(_seconds):
                return None

            with mock.patch("app.processing.preprocessor.asyncio.sleep", _fast_sleep):
                await p._wall_clock_backstop_loop()

            self.assertEqual(emitted, ["Heartbeat", "Heartbeat", "Heartbeat"])
            self.assertEqual(
                p._latest_backstop_ts, ts2,
                "ts3 is not later than ts2 -- the watermark must stay at ts2",
            )
        finally:
            p._db.close()


class BackstopTaskLifecycle(_Harness):

    def setUp(self):
        super().setUp()
        base = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        si = {"Key": 11330, "Type": "Practice", "Name": "Practice 1"}
        self._write_lines([
            json.dumps({"Type": "SessionInfo", "DateTime": _iso(base), "Json": si}),
        ])

    async def test_tail_follow_run_creates_and_cleanly_cancels_backstop_task(self):
        p = self._make()
        try:
            p._stop_follow.set()
            await p.run(tail_follow=True)
            self.assertEqual(p._db.get_meta("status"), "complete")
        finally:
            p._db.close()

    async def test_exception_mid_loop_still_cancels_a_lingering_backstop_task(self):
        base = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        si = {"Key": 11330, "Type": "Practice", "Name": "Practice 1"}
        self._write_lines([
            json.dumps({"Type": "SessionInfo", "DateTime": _iso(base), "Json": si}),
            json.dumps({"Type": "Heartbeat", "DateTime": _iso(base + timedelta(seconds=1)), "Json": {}}),
        ])
        p = self._make()
        try:
            p._stop_follow.set()

            def _boom(topic):
                raise RuntimeError("boom")

            p._discover_topic = _boom
            with self.assertRaises(RuntimeError):
                await p.run(tail_follow=True)
            self.assertTrue(p.failed)
        finally:
            p._db.close()


class BackstopMergeAndFlushLoopBranches(_Harness):

    def setUp(self):
        super().setUp()
        base = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        si = {"Key": 11330, "Type": "Practice", "Name": "Practice 1"}
        self._write_lines([
            json.dumps({"Type": "SessionInfo", "DateTime": _iso(base), "Json": si}),
        ])

    async def test_backstop_timestamp_wins_the_merge_into_last_ts(self):
        p = self._make()
        try:
            future_ts = datetime(2026, 7, 18, 11, 0, 0, tzinfo=timezone.utc)

            async def _fake_backstop_loop():
                p._latest_backstop_ts = future_ts
                try:
                    await asyncio.sleep(1e9)
                except asyncio.CancelledError:
                    raise

            p._wall_clock_backstop_loop = _fake_backstop_loop
            p._stop_follow.set()
            await p.run(tail_follow=True)
            self.assertEqual(p._latest_backstop_ts, future_ts)
            self.assertEqual(p._db.get_meta("status"), "complete")
        finally:
            p._db.close()

    async def test_flush_loop_breaks_when_running_flips_false_mid_iteration(self):
        p = self._make()
        try:
            base = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
            two_entries = [
                NormalizedMessage(
                    topic="Heartbeat", data={"n": 1}, envelope_ts=base,
                    utc_timestamp=base, offset_ms=0),
                NormalizedMessage(
                    topic="Heartbeat", data={"n": 2}, envelope_ts=base + timedelta(seconds=1),
                    utc_timestamp=base + timedelta(seconds=1), offset_ms=1000),
            ]
            p._normalizer.flush = lambda: two_entries

            orig_emit_flushed = p._emit_flushed_message
            calls = {"n": 0}

            def _emit_flushed_then_stop(msg):
                calls["n"] += 1
                if calls["n"] == 1:
                    p._running = False
                return orig_emit_flushed(msg)

            p._emit_flushed_message = _emit_flushed_then_stop
            await p.run()
            self.assertEqual(calls["n"], 1)
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
