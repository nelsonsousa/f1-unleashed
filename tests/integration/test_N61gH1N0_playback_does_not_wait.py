import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import main
from app.processing.preprocessor import SessionPreProcessor
from app.services import document_service, event_key_service

YEAR = 2026
EVENT = "Italian Grand Prix"
CACHE_KEY = "2026-09-06_Monza"
NO_WAIT_LIMIT_S = 5.0

SESSION_INFO = {
    "Meeting": {"Name": EVENT, "Location": "Monza", "Circuit": {"Key": 39, "ShortName": "Monza"}},
    "Key": 11354, "Type": "Practice", "Name": "Practice 1",
    "StartDate": "2026-09-04T12:30:00", "GmtOffset": "02:00:00",
}


def _lines(seconds=30):
    out = [{"Type": "SessionInfo", "DateTime": "2026-09-04T10:17:00.000Z", "Json": SESSION_INFO}]
    for i in range(1, seconds):
        ts = f"2026-09-04T10:17:{i:02d}.000Z"
        out.append({"Type": "Heartbeat", "DateTime": ts, "Json": {"Utc": ts}})
    out.append({"Type": "TrackStatus", "DateTime": "2026-09-04T10:17:05.000Z",
                "Json": {"Status": "1", "Message": "AllClear"}})
    return out


def _write_session(root: Path, year_dir=str(YEAR), cache_key=CACHE_KEY) -> Path:
    sess = root / "cache" / year_dir / cache_key / "Practice1"
    sess.mkdir(parents=True)
    (sess / "live.jsonl").write_text("\n".join(json.dumps(m) for m in _lines()) + "\n")
    return sess


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cache = self.root / "cache"
        self.build = mock.Mock(name="get_or_start_track_map_build")
        patches = [
            mock.patch.object(main, "CACHE_DIR", self.cache),
            mock.patch.object(document_service, "CACHE_DIR", self.cache),
            mock.patch.object(event_key_service, "event_for_cache_key",
                              side_effect=lambda year, key, **kw: (
                                  {"event_name": EVENT} if key == CACHE_KEY else None)),
            mock.patch.object(main, "get_or_start_track_map_build", self.build),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        main._track_map_on_demand_attempted.clear()
        self.addCleanup(main._track_map_on_demand_attempted.clear)

    def _proc(self, sess: Path) -> SessionPreProcessor:
        self.db_path = self.root / "session.db"
        with mock.patch("app.processing.database.transient_db_path", return_value=self.db_path):
            return SessionPreProcessor(sess, "practice")

    def _db(self):
        c = sqlite3.connect(self.db_path)
        try:
            meta = dict(c.execute("SELECT key, value FROM processing_meta").fetchall())
            rows = c.execute("SELECT COUNT(*), MAX(offset_ms) FROM messages").fetchone()
        finally:
            c.close()
        return meta, rows

    async def _run_replay(self, sess: Path) -> float:
        p = self._proc(sess)
        t0 = time.monotonic()
        try:
            await asyncio.wait_for(p.run(), timeout=NO_WAIT_LIMIT_S)
        finally:
            p.close()
        return time.monotonic() - t0


class ReplayDoesNotWaitForTheMap(_Base):
    """Replay does not wait for the map."""

    async def test_replay_with_no_map_and_a_stuck_build_completes_without_waiting(self):
        sess = _write_session(self.root)
        elapsed = await self._run_replay(sess)
        meta, (count, max_offset) = self._db()
        self.assertLess(elapsed, NO_WAIT_LIMIT_S)
        self.assertEqual(meta.get("status"), "complete")
        self.assertTrue(meta.get("start_time"))
        self.assertGreater(count, 0)
        self.assertGreater(max_offset, 0)

    async def test_the_build_is_still_started_in_the_background(self):
        sess = _write_session(self.root)
        await self._run_replay(sess)
        self.build.assert_called_with(YEAR, EVENT, CACHE_KEY)
        self.assertFalse((sess.parent / "trackMap.svg").exists())


class NoStartStateDelaysTheRun(_Base):
    """No start state delays the run."""

    async def _assert_not_delayed(self, sess):
        elapsed = await self._run_replay(sess)
        meta, (count, _) = self._db()
        self.assertLess(elapsed, NO_WAIT_LIMIT_S)
        self.assertEqual(meta.get("status"), "complete")
        self.assertGreater(count, 0)

    async def test_both_files_present(self):
        sess = _write_session(self.root)
        (sess.parent / "trackMap.svg").write_text("<svg/>")
        (sess.parent / "trackMetadata.json").write_text("{}")
        await self._assert_not_delayed(sess)
        self.build.assert_not_called()

    async def test_build_running(self):
        running = asyncio.get_running_loop().create_future()
        self.build.return_value = running
        sess = _write_session(self.root)
        await self._assert_not_delayed(sess)
        self.assertFalse(running.done())
        running.cancel()

    async def test_build_failed_earlier(self):
        catalog = self.cache / str(YEAR) / "document_catalog.json"
        catalog.parent.mkdir(parents=True, exist_ok=True)
        catalog.write_text(json.dumps({"events": {EVENT: {
            "event_name": EVENT, "url": None, "seen_utc": None, "downloaded_utc": None,
            "track_map": "failed", "failure": "timed out", "failure_kind": "timeout",
            "track_map_attempt_started_utc": "2026-09-04T09:00:00+00:00",
            "track_map_attempt_finished_utc": "2026-09-04T09:05:00+00:00",
            "track_map_built_utc": None, "attempts": 1}}}))
        sess = _write_session(self.root)
        await self._assert_not_delayed(sess)

    async def test_no_document(self):
        done = asyncio.get_running_loop().create_future()
        done.set_result("no_document")
        self.build.return_value = done
        sess = _write_session(self.root)
        await self._assert_not_delayed(sess)

    async def test_year_unparseable(self):
        sess = _write_session(self.root, year_dir="notayear")
        await self._assert_not_delayed(sess)
        self.build.assert_not_called()

    async def test_event_unknown_to_the_calendar(self):
        sess = _write_session(self.root, cache_key="1290_Unknown")
        await self._assert_not_delayed(sess)
        self.build.assert_not_called()

    async def test_calendar_lookup_error(self):
        sess = _write_session(self.root)
        with mock.patch.object(event_key_service, "event_for_cache_key",
                               side_effect=RuntimeError("calendar store broken")):
            await self._assert_not_delayed(sess)
        self.build.assert_not_called()


class TheBuildTriggerItself(_Base):
    """The build trigger itself."""

    def _trigger(self, sess):
        p = self._proc(sess)
        try:
            with mock.patch.object(main, "request_track_map_build_on_session_open") as request:
                p._start_track_map_build()
        finally:
            p.close()
        return request

    def test_missing_map_requests_the_build(self):
        request = self._trigger(_write_session(self.root))
        request.assert_called_once_with(YEAR, EVENT, CACHE_KEY)

    def test_only_the_svg_present_still_requests_the_build(self):
        sess = _write_session(self.root)
        (sess.parent / "trackMap.svg").write_text("<svg/>")
        self._trigger(sess).assert_called_once_with(YEAR, EVENT, CACHE_KEY)

    def test_only_the_metadata_present_still_requests_the_build(self):
        sess = _write_session(self.root)
        (sess.parent / "trackMetadata.json").write_text("{}")
        self._trigger(sess).assert_called_once_with(YEAR, EVENT, CACHE_KEY)

    def test_both_files_present_request_nothing(self):
        sess = _write_session(self.root)
        (sess.parent / "trackMap.svg").write_text("<svg/>")
        (sess.parent / "trackMetadata.json").write_text("{}")
        self._trigger(sess).assert_not_called()


class LiveCaptureDoesNotWaitForTheMap(_Base):
    """Live capture does not wait for the map."""

    async def test_tail_follow_writes_the_first_rows_without_waiting(self):
        sess = _write_session(self.root)
        p = self._proc(sess)
        task = asyncio.create_task(p.run(tail_follow=True))
        try:
            deadline = time.monotonic() + NO_WAIT_LIMIT_S
            rows = 0
            meta = {}
            while time.monotonic() < deadline:
                await asyncio.sleep(0.1)
                meta, (rows, _) = self._db()
                if rows and meta.get("start_time"):
                    break
            self.assertTrue(meta.get("start_time"))
            self.assertGreater(rows, 0)
        finally:
            await p.stop()
            await asyncio.wait_for(task, timeout=10)
            p.close()


class ReplayDurationIsFirstToLastMessage(_Base):
    """Replay duration is first to last message."""

    async def _engine_duration(self, sess):
        from app.processing.session import SessionEngine
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / f"engine-{time.monotonic_ns()}.db"):
            engine = SessionEngine(sess, "2026_2026-09-06_Monza_Practice1", "practice")
            await engine.start()
        edges = []
        try:
            deadline = time.monotonic() + NO_WAIT_LIMIT_S
            while not engine._preprocess_done.is_set() and time.monotonic() < deadline:
                edges.append(engine._data_edge_ms() or 0)
                await asyncio.sleep(0)
            self.assertTrue(engine._preprocess_done.is_set())
            meta_start = engine._db.get_meta("start_time")
            return engine._duration, meta_start, edges
        finally:
            await engine.stop()

    def _last_message_utc(self, sess):
        from app.processing.file_reader import _parse_timestamp
        return max(_parse_timestamp(json.loads(line)["DateTime"])
                   for line in (sess / "live.jsonl").read_text().splitlines())

    async def test_duration_equals_last_minus_first_and_never_decreases(self):
        sess = _write_session(self.root)
        duration, start_iso, edges = await self._engine_duration(sess)
        from datetime import datetime
        expected = (self._last_message_utc(sess) - datetime.fromisoformat(start_iso)).total_seconds()
        self.assertAlmostEqual(duration, expected, places=3)
        self.assertEqual(edges, sorted(edges))

    async def test_duration_is_identical_with_and_without_a_map(self):
        without = _write_session(self.root)
        d_without, _, _ = await self._engine_duration(without)
        other = Path(tempfile.mkdtemp(dir=self.root))
        with_map = _write_session(other)
        (with_map.parent / "trackMap.svg").write_text("<svg/>")
        (with_map.parent / "trackMetadata.json").write_text("{}")
        d_with, _, _ = await self._engine_duration(with_map)
        self.assertGreater(d_without, 0)
        self.assertEqual(d_without, d_with)


class CaughtUpIsReportedAfterTheBacklogIsWritten(_Base):
    """Caught up is reported after the backlog is written."""

    async def test_on_caught_up_runs_after_the_caught_up_flush_completed(self):
        sess = _write_session(self.root)
        (sess.parent / "trackMap.svg").write_text("<svg/>")
        (sess.parent / "trackMetadata.json").write_text("{}")
        p = self._proc(sess)
        flushes = {"started": 0, "finished": 0}
        real_flush = p._flush_buffer

        async def slow_flush():
            flushes["started"] += 1
            await asyncio.sleep(0.05)
            await real_flush()
            flushes["finished"] += 1

        p._flush_buffer = slow_flush
        seen = []
        caught_up = asyncio.Event()

        def on_caught_up():
            seen.append(dict(flushes, task_done=p._caught_up_flush_task.done()))
            caught_up.set()

        with mock.patch.object(p, "_wall_clock_backstop_loop", new=mock.AsyncMock()):
            task = asyncio.create_task(p.run(tail_follow=True, on_caught_up=on_caught_up))
            try:
                await asyncio.wait_for(caught_up.wait(), timeout=NO_WAIT_LIMIT_S)
            finally:
                await p.stop()
                await asyncio.wait_for(task, timeout=10)
                p.close()
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0]["task_done"])
        self.assertEqual(seen[0]["started"], seen[0]["finished"])


if __name__ == "__main__":
    unittest.main()
