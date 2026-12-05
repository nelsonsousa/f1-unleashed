"""738 playback loop cpu."""
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.processing.clock import PlaybackClock
from app.processing.session import SessionEngine, TICK_INTERVAL

N_CARS = 20
UPDATE_INTERVAL_MS = 200
N_UPDATE_EVENTS = 24
N_TICKS = 300


def _build_messages():
    messages = []
    for event_i in range(1, N_UPDATE_EVENTS + 1):
        offset_ms = event_i * UPDATE_INTERVAL_MS
        for car in range(N_CARS):
            messages.append(
                (offset_ms, f"livePosition:{car}", {"car": car, "offset": offset_ms})
            )
    return messages


class _CountingConn:
    def __init__(self, edge_ms):
        self._edge_ms = edge_ms
        self.edge_query_calls = 0

    def execute(self, sql, *_args):
        if "MAX(offset_ms)" in sql:
            self.edge_query_calls += 1
        return self

    def fetchone(self):
        return (self._edge_ms,)

    def fetchall(self):
        return []


class _FakeDB:
    def __init__(self, messages, edge_ms):
        self._messages = messages
        self._conn = _CountingConn(edge_ms)
        self.get_late_messages_calls = 0
        self.get_messages_in_range_calls = 0
        self.get_max_rowid_calls = 0
        self._max_rowid = len(messages)

    def get_max_rowid(self):
        self.get_max_rowid_calls += 1
        return self._max_rowid

    def get_late_messages(self, _after_rowid, _max_offset_ms, _up_to_rowid=None):
        self.get_late_messages_calls += 1
        return [], self.get_max_rowid()

    def get_messages_in_range(self, from_ms, to_ms, _max_rowid=None):
        self.get_messages_in_range_calls += 1
        return [(o, t, d) for (o, t, d) in self._messages if from_ms < o <= to_ms]


def _make_engine(db: _FakeDB) -> SessionEngine:
    engine = SessionEngine(
        session_path=Path("/nonexistent/738-cpu-test-session"),
        session_name="738-cpu-test",
        live=False,
    )
    start = datetime(2026, 9, 3, 12, 0, 0, tzinfo=timezone.utc)
    engine._start_time = start
    engine._db = db
    engine._duration = 3600.0
    engine._preprocess_done.set()
    engine._running = True
    engine._clients = {1: _FakeWebSocket()}
    engine._clock = PlaybackClock(start)
    engine._clock.play()
    return engine


class _FakeWebSocket:
    def __init__(self):
        self.sent: list[str] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(data)


def _drive_loop_for_n_ticks(engine: SessionEngine, n_ticks: int):
    fake_mono = [1_000_000.0]

    def fake_monotonic():
        return fake_mono[0]

    call_count = [0]

    async def fake_sleep(duration):
        fake_mono[0] += duration
        call_count[0] += 1
        if call_count[0] >= n_ticks:
            engine._running = False

    with mock.patch("time.monotonic", side_effect=fake_monotonic), \
            mock.patch("app.processing.session.asyncio.sleep", side_effect=fake_sleep):
        import asyncio as _asyncio
        _asyncio.run(engine._playback_loop())

    return call_count[0]


EDGE_QUERY_MAX = N_UPDATE_EVENTS * 2
LATE_MESSAGES_MAX = 2
DATA_BROADCAST_MAX = N_UPDATE_EVENTS * 2
CLOCK_HEARTBEAT_MAX = N_TICKS - 1


class UnconditionalPerTickDBQueriesScaleWithTicksNotData(unittest.TestCase):

    def test_edge_query_count_stays_bounded_by_data_volume_not_tick_count(self):
        db = _FakeDB(_build_messages(), edge_ms=N_UPDATE_EVENTS * UPDATE_INTERVAL_MS)
        engine = _make_engine(db)

        actual_ticks = _drive_loop_for_n_ticks(engine, N_TICKS)
        self.assertEqual(
            actual_ticks, N_TICKS,
            f"test harness drove {actual_ticks} ticks, expected exactly {N_TICKS}")

        self.assertLessEqual(
            db._conn.edge_query_calls, EDGE_QUERY_MAX,
            f"_data_edge_ms()'s MAX(offset_ms) query fired "
            f"{db._conn.edge_query_calls} times over {N_TICKS} simulated "
            f"ticks carrying only {N_UPDATE_EVENTS} logical data events "
            f"(bound: {EDGE_QUERY_MAX}) -- this value is invariant once the "
            f"DB build is complete, so re-issuing it once per tick, "
            f"forever, for the life of the playback session is the bug "
            f"this test exists to catch")

    def test_late_message_query_count_stays_bounded_not_once_per_tick(self):
        db = _FakeDB(_build_messages(), edge_ms=N_UPDATE_EVENTS * UPDATE_INTERVAL_MS)
        engine = _make_engine(db)

        _drive_loop_for_n_ticks(engine, N_TICKS)

        self.assertLessEqual(
            db.get_late_messages_calls, LATE_MESSAGES_MAX,
            f"get_late_messages() fired {db.get_late_messages_calls} times "
            f"over {N_TICKS} simulated ticks, every one of them returning "
            f"zero rows (static replay DB) (bound: {LATE_MESSAGES_MAX}) -- "
            f"its own docstring identifies this as a live-capture-only "
            f"mechanism with no possible use once a replay DB is closed "
            f"and static, yet it runs unconditionally on every tick "
            f"regardless")


class PerCarBroadcastFanOutSendsOneMessagePerRowNotPerEvent(unittest.TestCase):

    def test_data_broadcasts_stay_bounded_by_event_count_not_row_count(self):
        db = _FakeDB(_build_messages(), edge_ms=N_UPDATE_EVENTS * UPDATE_INTERVAL_MS)
        engine = _make_engine(db)
        ws = engine._clients[1]

        _drive_loop_for_n_ticks(engine, N_TICKS)

        sent = [__import__("json").loads(s) for s in ws.sent]
        data_sends = [m for m in sent if m.get("topic", "").startswith("livePosition:")]

        total_rows_delivered = N_UPDATE_EVENTS * N_CARS
        self.assertLessEqual(
            len(data_sends), DATA_BROADCAST_MAX,
            f"{len(data_sends)} individual livePosition broadcasts were "
            f"sent for {N_UPDATE_EVENTS} logical update events across "
            f"{N_CARS} cars ({total_rows_delivered} rows total) (bound: "
            f"{DATA_BROADCAST_MAX}) -- current code broadcasts once PER "
            f"ROW with no batching of same-tick per-car messages into one "
            f"frame, an ~{N_CARS}x fan-out over what a single incoming "
            f"packet should cost to deliver")

    def test_clock_heartbeat_stays_bounded_not_once_per_tick(self):
        db = _FakeDB(_build_messages(), edge_ms=N_UPDATE_EVENTS * UPDATE_INTERVAL_MS)
        engine = _make_engine(db)
        ws = engine._clients[1]

        _drive_loop_for_n_ticks(engine, N_TICKS)

        sent = [__import__("json").loads(s) for s in ws.sent]
        clock_sends = [m for m in sent if m.get("topic") == "state:clock"]

        self.assertLessEqual(
            len(clock_sends), CLOCK_HEARTBEAT_MAX,
            f"state:clock heartbeat was broadcast {len(clock_sends)} times "
            f"over {N_TICKS} simulated ticks (bound: {CLOCK_HEARTBEAT_MAX}) "
            f"-- current code sends it unconditionally on every tick "
            f"regardless of UI-perceivable need, with no throttling "
            f"independent of the 62.5Hz loop cadence")


class _FakeLiveDB:
    def __init__(self, late_rows):
        self._late_rows = list(late_rows)
        self.get_late_messages_calls = 0
        self.get_messages_in_range_calls = 0

    def get_max_rowid(self):
        return 0

    def get_topic_history(self, _topic, _max_offset_ms):
        return []

    def get_late_messages(self, after_rowid, _max_offset_ms, _up_to_rowid=None):
        self.get_late_messages_calls += 1
        if self.get_late_messages_calls == 1:
            rows, self._late_rows = self._late_rows, []
            return rows, after_rowid + len(rows)
        return [], after_rowid

    def get_messages_in_range(self, _from_ms, _to_ms, _max_rowid=None):
        self.get_messages_in_range_calls += 1
        return []


def _make_live_engine(db: _FakeLiveDB) -> SessionEngine:
    engine = SessionEngine(
        session_path=Path("/nonexistent/738-cpu-test-session-live"),
        session_name="738-cpu-test-live",
        live=True,
    )
    start = datetime(2026, 9, 3, 12, 0, 0, tzinfo=timezone.utc)
    engine._start_time = start
    engine._db = db
    engine._duration = 3600.0
    engine._running = True
    engine._clients = {1: _FakeWebSocket()}
    engine._clock = PlaybackClock(start)
    engine._clock.play()
    return engine


class LiveEngineStillCallsGetLateMessages(unittest.TestCase):

    def test_live_engine_still_calls_get_late_messages_and_delivers_its_rows(self):
        late_row = (1234, "trackStatus", {"status": "green"})
        db = _FakeLiveDB(late_rows=[late_row])
        engine = _make_live_engine(db)
        ws = engine._clients[1]

        with mock.patch.object(SessionEngine, "_live_edge_ms", return_value=None):
            _drive_loop_for_n_ticks(engine, 3)

        self.assertGreaterEqual(
            db.get_late_messages_calls, 3,
            f"get_late_messages() was called {db.get_late_messages_calls} "
            f"time(s) over 3 ticks on a LIVE engine (self._live=True) -- "
            f"expected once per tick, unchanged from pre-fix behaviour; "
            f"the fix must only gate this call for NON-live engines, not "
            f"live ones")

        sent = [__import__("json").loads(s) for s in ws.sent]
        late_sends = [m for m in sent if m.get("topic") == "trackStatus"]
        self.assertEqual(
            len(late_sends), 1,
            f"expected exactly one broadcast of the row returned by "
            f"get_late_messages(), got {len(late_sends)}: {late_sends}")
        self.assertEqual(late_sends[0]["data"], {"status": "green"})
        self.assertEqual(late_sends[0]["offset_ms"], 1234)


class SingleRowPerTickUsesUnbatchedBroadcast(unittest.TestCase):

    def test_single_deliverable_row_sent_unbatched_not_wrapped_in_batch_topic(self):
        single_row = (500, "trackStatus", {"status": "green"})
        db = _FakeDB([single_row], edge_ms=500)
        engine = _make_engine(db)
        ws = engine._clients[1]

        _drive_loop_for_n_ticks(engine, 1)

        sent = [__import__("json").loads(s) for s in ws.sent]

        batch_sends = [m for m in sent if m.get("topic") == "batch"]
        self.assertEqual(
            batch_sends, [],
            f"a single deliverable row must not be wrapped in a 'batch' "
            f"frame, got: {batch_sends}")

        direct_sends = [m for m in sent if m.get("topic") == "trackStatus"]
        self.assertEqual(
            len(direct_sends), 1,
            f"expected exactly one unbatched trackStatus broadcast for the "
            f"single deliverable row, got {len(direct_sends)}: {direct_sends}")
        self.assertEqual(direct_sends[0]["data"], {"status": "green"})
        self.assertEqual(direct_sends[0]["offset_ms"], 500)


if __name__ == "__main__":
    unittest.main()
