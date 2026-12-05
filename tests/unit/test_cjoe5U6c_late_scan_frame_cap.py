import asyncio
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.processing.clock import PlaybackClock
from app.processing.session import SessionEngine

CAP = 5000
TOTAL = 12000


class _Conn:
    def execute(self, *_a):
        return self

    def fetchone(self):
        return (10_000_000,)

    def fetchall(self):
        return []


class _DB:
    def __init__(self):
        self._conn = _Conn()
        self.calls = 0

    def get_max_rowid(self):
        return TOTAL

    def get_late_messages(self, _mark, _max_offset, _up_to_rowid=None):
        self.calls += 1
        if self.calls > 1:
            return [], TOTAL
        return [(i, f"livePosition:{i % 20}", {"i": i}) for i in range(TOTAL)], TOTAL

    def get_messages_in_range(self, _a, _b, _max_rowid=None):
        return []


class _WS:
    def __init__(self):
        self.sent = []

    async def send_text(self, data):
        self.sent.append(data)


class LateScanFrameCap(unittest.TestCase):

    def run_loop(self):
        start = datetime(2026, 9, 3, 12, 0, 0, tzinfo=timezone.utc)
        engine = SessionEngine(session_path=Path("/nonexistent/q4"), session_name="q4", live=False)
        engine._start_time = start
        engine._db = _DB()
        engine._duration = 3600.0
        engine._running = True
        ws = _WS()
        engine._clients = {1: ws}
        engine._clock = PlaybackClock(start)
        engine._clock.play()
        ticks = [0]
        mono = [1_000_000.0]

        async def fake_sleep(d):
            mono[0] += d
            ticks[0] += 1
            if ticks[0] >= 3:
                engine._running = False

        with mock.patch("time.monotonic", side_effect=lambda: mono[0]), \
                mock.patch("app.processing.session.asyncio.sleep", side_effect=fake_sleep):
            asyncio.run(engine._playback_loop())
        return [json.loads(s) for s in ws.sent]

    def test_q4_no_batch_frame_exceeds_5000_rows(self):
        frames = [m for m in self.run_loop() if m.get("topic") == "batch"]
        self.assertTrue(frames)
        self.assertLessEqual(max(len(f["data"]) for f in frames), CAP)

    def test_q4_split_frames_keep_every_row_in_order(self):
        frames = [m for m in self.run_loop() if m.get("topic") == "batch"]
        offsets = [r["offset_ms"] for f in frames for r in f["data"]]
        self.assertEqual(offsets, list(range(TOTAL)))


if __name__ == "__main__":
    unittest.main()
