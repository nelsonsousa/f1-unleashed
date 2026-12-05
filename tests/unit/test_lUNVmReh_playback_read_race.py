import asyncio
import json
import random
import tempfile
import threading
import time
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from app.processing.clock import ClockState
from app.processing.database import SessionDatabase
from app.processing.session import SessionEngine


class FakeClock:
    def __init__(self, targets_ms, state=ClockState.PLAYING):
        self.state = state
        self.speed = 1.0
        self._targets = list(targets_ms)
        self._ticks = 0
        self.offset_seconds = 0.0

    def tick(self):
        if self._ticks < len(self._targets):
            self.offset_seconds = self._targets[self._ticks] / 1000.0
        self._ticks += 1

    def seek_to_offset(self, offset_seconds):
        self.offset_seconds = offset_seconds

    def play(self):
        self.state = ClockState.PLAYING

    def pause(self):
        self.state = ClockState.PAUSED


class RecordingSocket:
    def __init__(self, on_send=None):
        self.sent = []
        self.on_send = on_send

    async def send_text(self, data):
        self.sent.append(json.loads(data))
        if self.on_send:
            self.on_send()

    def ids(self):
        out = []
        for message in self.sent:
            if message.get("topic") == "batch":
                out.extend(m["data"]["id"] for m in message["data"])
            elif message.get("topic") == "t":
                out.append(message["data"]["id"])
        return out


class ConnProxy:
    def __init__(self, conn, hooks):
        self._conn = conn
        self._hooks = hooks

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def execute(self, sql, *args):
        if "MAX(rowid)" in sql:
            self._hooks.fire("pre_mark")
        result = self._conn.execute(sql, *args)
        if "NOT INDEXED" in sql:
            self._hooks.fire("post_late_select")
        return result


class Hooks:
    def __init__(self):
        self.tick = 0
        self.plan = {}
        self.fired = []

    def at(self, tick, point, action):
        self.plan[(tick, point)] = action

    def fire(self, point):
        action = self.plan.pop((self.tick, point), None)
        if action:
            self.fired.append((self.tick, point))
            action()


def rows_for(first_id, offsets, topic="t"):
    return [(o, topic, json.dumps({"id": first_id + i})) for i, o in enumerate(offsets)]


class RaceCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.writer = SessionDatabase(root / "s", db_path=root / "s.db")
        self.writer.open()
        self.addCleanup(self.writer.close)
        self.reader = SessionDatabase(root / "s", db_path=root / "s.db")
        self.reader.open()
        self.addCleanup(self.reader.close)
        self.hooks = Hooks()
        self.reader._conn = ConnProxy(self.reader._conn, self.hooks)
        self.writer.save_messages(rows_for(1, [i * 100 for i in range(10)]))
        self.next_id = 11
        self.late_calls = []
        real_late = self.reader.get_late_messages

        def late(*args, **kwargs):
            self.late_calls.append((args, kwargs))
            result = real_late(*args, **kwargs)
            self.hooks.fire("post_late")
            return result

        self.reader.get_late_messages = late

    def commit(self, offsets):
        def action():
            self.writer.save_messages(rows_for(self.next_id, offsets))
            self.next_id += len(offsets)
        return action

    def make_engine(self, clock, done=False, ws=None):
        engine = SessionEngine(
            session_path=Path("/nonexistent/lUNVmReh"),
            session_name="lUNVmReh",
            live=False,
        )
        engine._db = self.reader
        engine._duration = 3600.0
        engine._running = True
        self.ws = ws or RecordingSocket()
        engine._clients = {1: self.ws}
        engine._clock = clock
        if done:
            engine._preprocess_done.set()
        return engine

    def drive(self, engine, n_ticks, after_tick=None):
        hooks = self.hooks

        async def fake_sleep(_duration):
            if after_tick:
                after_tick(hooks.tick)
            hooks.tick += 1
            if hooks.tick >= n_ticks:
                engine._running = False

        with mock.patch.object(SessionEngine, "_live_edge_ms", return_value=None), \
                mock.patch("app.processing.session.asyncio.sleep", side_effect=fake_sleep):
            asyncio.run(engine._playback_loop())

    def db_ids(self):
        rows = self.writer._conn.execute("SELECT data FROM messages").fetchall()
        return sorted(json.loads(r[0])["id"] for r in rows)

    def assert_exactly_once(self, expected_ids=None):
        delivered = Counter(self.ws.ids())
        expected = expected_ids if expected_ids is not None else self.db_ids()
        duplicated = sorted(i for i, n in delivered.items() if n > 1)
        lost = sorted(set(expected) - set(delivered))
        self.assertEqual(
            (duplicated, lost), ([], []),
            f"delivered more than once: {duplicated}; never delivered: {lost}")


TARGETS = [900, 1000, 1100, 1200, 1300, 1400]


class CommitInsideATick(RaceCase):
    def test_commit_between_late_scan_and_range_read_is_delivered_exactly_once(self):
        self.hooks.at(1, "post_late", self.commit([950, 990]))
        self.drive(self.make_engine(FakeClock(TARGETS)), 5)
        self.assertIn((1, "post_late"), self.hooks.fired)
        self.assert_exactly_once()

    def test_commit_between_late_select_and_mark_query_is_not_lost(self):
        self.hooks.at(1, "post_late_select", self.commit([500, 700]))
        self.drive(self.make_engine(FakeClock(TARGETS)), 5)
        self.assertIn((1, "post_late_select"), self.hooks.fired)
        self.assert_exactly_once()

    def test_late_rows_and_in_range_rows_in_one_commit_are_each_delivered_once(self):
        self.hooks.at(1, "post_late_select", self.commit([500, 700, 950, 990]))
        self.drive(self.make_engine(FakeClock(TARGETS)), 5)
        self.assert_exactly_once()

    def test_single_late_row_commit_is_delivered_once(self):
        self.hooks.at(2, "post_late_select", self.commit([800]))
        self.drive(self.make_engine(FakeClock(TARGETS)), 5)
        self.assert_exactly_once()

    def test_commit_before_the_mark_query_is_delivered_exactly_once(self):
        self.hooks.at(1, "pre_mark", self.commit([500, 950]))
        self.drive(self.make_engine(FakeClock(TARGETS)), 5)
        self.assertIn((1, "pre_mark"), self.hooks.fired)
        self.assert_exactly_once()

    def test_commit_during_the_late_batch_send_is_delivered_exactly_once(self):
        fired = []

        def on_send():
            if not fired and self.hooks.tick == 1:
                fired.append(True)
                self.commit([960, 980])()

        late_row = self.commit([300])
        engine = self.make_engine(FakeClock(TARGETS), ws=RecordingSocket(on_send))
        self.drive(engine, 5, after_tick=lambda tick: late_row() if tick == 0 else None)
        self.assertTrue(fired)
        self.assert_exactly_once()


class ControlCases(RaceCase):
    def test_commit_after_the_tick_is_delivered_exactly_once(self):
        action = self.commit([950, 990, 400])
        self.drive(self.make_engine(FakeClock(TARGETS)), 5,
                   after_tick=lambda tick: action() if tick == 1 else None)
        self.assert_exactly_once()

    def test_no_commit_delivers_each_row_once(self):
        self.drive(self.make_engine(FakeClock(TARGETS)), 4)
        self.assert_exactly_once()

    def test_after_preprocessing_is_done_a_row_above_the_stale_mark_is_still_delivered(self):
        action = self.commit([1050])
        engine = self.make_engine(FakeClock(TARGETS), done=True)
        self.drive(engine, 5, after_tick=lambda tick: action() if tick == 1 else None)
        self.assertEqual(self.late_calls, [])
        self.assertIn(11, self.ws.ids())
        self.assertEqual(Counter(self.ws.ids())[11], 1)

    def test_rows_committed_in_the_last_tick_before_done_are_delivered_by_the_late_tail(self):
        self.hooks.at(0, "post_late", self.commit([200, 1050]))
        engine = self.make_engine(FakeClock(TARGETS))

        def after_tick(tick):
            if tick == 0:
                engine._preprocess_done.set()

        self.drive(engine, 5, after_tick=after_tick)
        self.assertEqual(len(self.late_calls), 2)
        self.assert_exactly_once()


class SeekRestore(RaceCase):
    def run_seek(self, commit_after_state):
        engine = self.make_engine(FakeClock([1000, 1100, 1200], state=ClockState.PAUSED))
        engine._send_restore_extras = mock.AsyncMock()
        real_state = self.reader.get_state_at

        def state_at(offset_ms):
            result = real_state(offset_ms)
            if commit_after_state:
                self.commit([500, 700])()
            return result

        self.reader.get_state_at = state_at
        asyncio.run(engine._seek(0.9))
        engine._clock.state = ClockState.PLAYING
        self.hooks.tick = 0
        self.drive(engine, 3)

    def test_row_committed_between_the_restore_query_and_the_mark_is_delivered_by_the_next_tick(self):
        self.run_seek(True)
        delivered = Counter(self.ws.ids())
        self.assertEqual(delivered[11], 1)
        self.assertEqual(delivered[12], 1)

    def test_seek_without_a_concurrent_commit_does_not_redeliver_rows_in_the_restore(self):
        self.run_seek(False)
        self.assertEqual([i for i in self.ws.ids() if i <= 10], [])


class DatabaseBounds(RaceCase):
    def test_late_messages_without_a_bound_reports_the_current_max_rowid(self):
        self.writer.save_messages(rows_for(11, [5]))
        rows, mark = self.reader.get_late_messages(0, 50)
        self.assertEqual(mark, 11)
        self.assertEqual([r[2]["id"] for r in rows], [1, 11])

    def test_late_messages_with_a_bound_excludes_rows_above_it_and_returns_it_as_the_mark(self):
        self.writer.save_messages(rows_for(11, [5, 6]))
        rows, mark = self.reader.get_late_messages(2, 250, 11)
        self.assertEqual(mark, 11)
        self.assertEqual(sorted(r[2]["id"] for r in rows), [3, 11])

    def test_range_without_a_bound_returns_every_row_in_the_interval(self):
        self.writer.save_messages(rows_for(11, [150]))
        rows = self.reader.get_messages_in_range(100, 200)
        self.assertEqual(sorted(r[2]["id"] for r in rows), [3, 11])

    def test_range_with_a_bound_excludes_rows_above_it(self):
        self.writer.save_messages(rows_for(11, [150]))
        rows = self.reader.get_messages_in_range(100, 200, 10)
        self.assertEqual([r[2]["id"] for r in rows], [3])
        rows = self.reader.get_messages_in_range(100, 200, 11)
        self.assertEqual(sorted(r[2]["id"] for r in rows), [3, 11])

    def test_range_with_a_bound_still_uses_the_offset_index(self):
        statements = []
        self.reader._conn._conn.set_trace_callback(statements.append)
        self.reader.get_messages_in_range(100, 200, 10)
        self.reader._conn._conn.set_trace_callback(None)
        sql = next(s for s in statements if "offset_ms >" in s)
        plan = " ".join(str(r[3]) for r in self.reader._conn._conn.execute("EXPLAIN QUERY PLAN " + sql))
        self.assertIn("idx_msg_offset", plan)


class ConcurrentWriter(RaceCase):
    def test_every_row_is_delivered_exactly_once_while_a_writer_commits_continuously(self):
        rng = random.Random(970)
        state = {"cur": 1000, "done": False, "last_id": 0}
        writer = SessionDatabase(Path(self._tmp.name) / "s", db_path=Path(self._tmp.name) / "s.db")
        writer.open()
        self.addCleanup(writer.close)

        def write():
            deadline = time.monotonic() + 2.5
            next_id = 1000
            while time.monotonic() < deadline:
                batch = []
                for _ in range(rng.randint(5, 40)):
                    state["cur"] += rng.randint(1, 20)
                    lag = rng.randint(100, 400) if rng.random() < 0.3 else 0
                    batch.append((state["cur"] - lag, "t", json.dumps({"id": next_id})))
                    next_id += 1
                writer.save_messages(batch)
                time.sleep(rng.random() * 0.001)
            state["last_id"] = next_id
            state["done"] = True

        thread = threading.Thread(target=write)
        engine = self.make_engine(FakeClock([]), ws=RecordingSocket(lambda: time.sleep(0.0005)))
        engine._clock = StressClock(state)
        after_done = [0]

        async def fake_sleep(_duration):
            time.sleep(0.0002)
            if state["done"]:
                after_done[0] += 1
                if after_done[0] >= 4:
                    engine._running = False

        started = time.monotonic()
        thread.start()
        with mock.patch.object(SessionEngine, "_live_edge_ms", return_value=None), \
                mock.patch("app.processing.session.asyncio.sleep", side_effect=fake_sleep):
            asyncio.run(engine._playback_loop())
        thread.join()
        self.assertLess(time.monotonic() - started, 10.0)
        delivered = Counter(self.ws.ids())
        expected = set(range(1000, state["last_id"])) | set(range(1, 11))
        duplicated = sorted(i for i, n in delivered.items() if n > 1)
        lost = sorted(expected - set(delivered))
        self.assertEqual(
            (len(duplicated), len(lost)), (0, 0),
            f"{len(duplicated)} rows delivered more than once (first {duplicated[:5]}), "
            f"{len(lost)} never delivered (first {lost[:5]})")


class StressClock(FakeClock):
    def __init__(self, state):
        super().__init__([])
        self._shared = state

    def tick(self):
        self.offset_seconds = self._shared["cur"] / 1000.0


if __name__ == "__main__":
    unittest.main()
