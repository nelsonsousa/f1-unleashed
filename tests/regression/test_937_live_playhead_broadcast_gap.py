"""937 live playhead broadcast gap."""
import asyncio
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.processing.clock import PlaybackClock
from app.processing.session import SessionEngine


class _FakeConn:
    def __init__(self, edge_ms):
        self._edge_ms = edge_ms

    def execute(self, sql, *_args):
        return self

    def fetchone(self):
        return (self._edge_ms,)

    def fetchall(self):
        return []


class _FakeDB:
    def __init__(self, edge_ms):
        self._conn = _FakeConn(edge_ms)


class _FakeWebSocket:
    def __init__(self):
        self.sent: list[str] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(data)


def _make_live_engine(edge_ms: int) -> SessionEngine:
    engine = SessionEngine(
        session_path=Path("/nonexistent/937-live-playhead-session"),
        session_name="937-live-playhead",
        live=True,
    )
    start = datetime(2026, 9, 3, 12, 0, 0, tzinfo=timezone.utc)
    engine._start_time = start
    engine._db = _FakeDB(edge_ms)
    engine._duration = 0.0
    engine._running = True
    engine._clients = {1: _FakeWebSocket()}
    engine._clock = PlaybackClock(start)
    engine._preprocess_done = asyncio.Event()
    return engine


def _drive_track_duration_for_n_ticks(engine: SessionEngine, n_ticks: int):
    call_count = [0]

    async def fake_sleep(_duration):
        call_count[0] += 1
        if call_count[0] >= n_ticks:
            engine._running = False

    with mock.patch("app.processing.session.asyncio.sleep", side_effect=fake_sleep):
        asyncio.run(engine._track_duration())

    return call_count[0]


class LivePlayheadNeverBroadcastDuringLiveSession(unittest.TestCase):

    def test_state_stream_progress_is_broadcast_during_a_live_session(self):
        engine = _make_live_engine(edge_ms=42_000)
        ws = engine._clients[1]

        ticks = _drive_track_duration_for_n_ticks(engine, n_ticks=5)
        self.assertEqual(ticks, 5, "test harness did not drive the expected number of ticks")

        sent = [__import__("json").loads(s) for s in ws.sent]
        progress_sends = [m for m in sent if m.get("topic") == "state:stream-progress"]

        self.assertGreaterEqual(
            len(progress_sends), 1,
            f"state:stream-progress was broadcast {len(progress_sends)} time(s) over "
            f"5 simulated ~1s ticks of a LIVE SessionEngine (self._live=True) -- "
            f"_track_duration's live branch only broadcasts 'bufferEdges' and "
            f"'streamLive', never calling _push_scrubber_state() (which is what "
            f"carries self._duration, the strongest existing candidate for 'the "
            f"timestamp of the last processed message'); this is why acceptance "
            f"criteria 10/11 [C1/C2/C3] of task 937 -- 'the live playhead value "
            f"updates on a roughly-1-second cadence while a session is live' -- "
            f"do not hold today: there is no periodic push of this value at all "
            f"while a session is live, only when it has already finished preprocessing")


if __name__ == "__main__":
    unittest.main()
