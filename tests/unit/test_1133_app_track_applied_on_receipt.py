import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.processing.message_bus import SessionMessageBus
from app.processing.processors import publisher_processor as pp

START = datetime(2026, 11, 29, 15, 0, 0, tzinfo=timezone.utc)
SESSION = Path("/data/cache/2026/Doha_2026-11-29/Qualifying")
TRACK = ("trackSource", "trackSectors", "trackCorners", "trackCalibration")
HELLO = {"topic": "state:hello", "data": {"publisher_now": START.isoformat(), "tz": "UTC",
                                          "session_start": START.isoformat()}}


def at(ms):
    return START + timedelta(milliseconds=ms)


def batch(*rows):
    return {"topic": "batch", "data": [{"topic": t, "data": {"n": o}, "offset_ms": o} for o, t in rows]}


class TrackInformationIsAppliedOnReceipt(unittest.TestCase):
    def setUp(self):
        self.bus = SessionMessageBus()
        self.got = []
        self.bus.tap(lambda t, d, c: self.got.append((t, c)))
        self.proc = pp.PublisherProcessor(self.bus, "qualifying", SESSION)
        self.bus.on_clock(self.proc._on_clock, priority=pp.CLOCK_PRIORITY)
        self.proc._on_frame(HELLO)

    def received(self):
        return [(t, c) for t, c in self.got if t != "Heartbeat"]

    def test_track_topics_are_not_held_until_their_offset(self):
        self.bus.emit("Heartbeat", {}, at(1000))
        self.proc._on_frame(batch(*[(600_000, t) for t in TRACK], (600_000, "driverDelta:1")))
        self.assertEqual(self.received(), [(t, at(1000)) for t in TRACK])

    def test_track_topics_received_before_the_clock_starts_come_out_on_its_first_tick(self):
        self.proc._on_frame(batch(*[(600_000, t) for t in TRACK], (600_000, "driverDelta:1")))
        self.assertEqual(self.received(), [])
        self.assertIsNone(self.bus.session_start)
        self.bus.emit("Heartbeat", {}, at(0))
        self.assertEqual(self.received(), [(t, at(0)) for t in TRACK])

    def test_other_topics_keep_the_clock(self):
        self.bus.emit("Heartbeat", {}, at(1000))
        self.proc._on_frame(batch((5000, "driverDelta:1")))
        self.assertEqual(self.received(), [])
        self.bus.emit("Heartbeat", {}, at(5000))
        self.assertEqual(self.received(), [("driverDelta:1", at(5000))])

    def test_track_topics_left_over_at_session_end_are_not_lost(self):
        self.proc._on_frame(batch((600_000, "trackCalibration")))
        self.proc.on_session_end(at(2000))
        self.assertEqual(self.received(), [("trackCalibration", at(2000))])


if __name__ == "__main__":
    unittest.main()
