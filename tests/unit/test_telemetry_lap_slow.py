"""Telemetry lap slow."""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.telemetry_lap_processor import TelemetryLapProcessor

T0 = datetime(2026, 11, 1, 21, 0, 0, tzinfo=timezone.utc)
CAR = "63"
FAST = 200.0


def at(t):
    return T0 + timedelta(seconds=t)


def run_session(cls_type="PUSH", slow_from=200, slow_to=215, slow_speed=100.0, session="qualifying",
                status_after=None, cls_lap=4):
    bus = SessionMessageBus()
    proc = TelemetryLapProcessor(bus, session, Path("/nonexistent/Qualifying"))
    proc._table_loaded = True
    proc.subscribe()
    got = []

    def cap(topic, data, clock_time):
        if topic.startswith(f"slowLap:{CAR}:"):
            reply = {"lap": int(topic.split(":")[2]), "trackPct": data["trackPct"], "type": "SLOW"}
            got.append(reply)
            bus.emit(f"driverLapClassification:{CAR}", reply, clock_time)
    bus.tap(cap)
    bus.emit("driverStatus:" + CAR, "PIT", at(0))
    bus.emit("trackStatus", {"status": "green"}, at(0))
    for t in range(0, 261):
        if t == 5:
            bus.emit("driverStatus:" + CAR, "TRACK", at(t))
        if status_after is not None and t == status_after[0]:
            bus.emit("driverStatus:" + CAR, status_after[1], at(t))
        if t == 184:
            bus.emit(f"driverLapClassification:{CAR}", {"lap": cls_lap, "trackPct": 0.0, "type": cls_type}, at(t))
        if t >= 5:
            u = 4.0 + (100.0 / 60.0) * (t - 5)
            bus.emit(f"livePosition:{CAR}", {"dp": u % 100.0, "offsetMs": t * 1000}, at(t))
            speed = slow_speed if slow_from <= t < slow_to else FAST
            bus.emit(f"liveTelemetry:{CAR}", {"valid": True, "offsetMs": t * 1000, "speed": speed}, at(t))
    return [d for d in got if d["type"] == "SLOW"]


class SlowLap(unittest.TestCase):
    def test_push_lap_run_well_below_the_fastest_lap_is_slow_once(self):
        slow = run_session()
        self.assertEqual(len(slow), 1)
        self.assertEqual(slow[0]["lap"], 4)
        self.assertIsNotNone(slow[0]["trackPct"])

    def test_a_long_slow_run_emits_once(self):
        self.assertEqual(len(run_session(slow_from=190, slow_to=230)), 1)

    def test_speed_14_percent_below_is_not_slow(self):
        self.assertEqual(run_session(slow_speed=FAST * 0.86), [])

    def test_speed_16_percent_below_is_slow(self):
        self.assertEqual(len(run_session(slow_speed=FAST * 0.84)), 1)

    def test_run_shorter_than_two_seconds_is_not_slow(self):
        self.assertEqual(run_session(slow_from=200, slow_to=202), [])

    def test_fewer_than_four_slow_samples_is_not_slow(self):
        self.assertEqual(run_session(slow_from=200, slow_to=203), [])

    def test_normal_speed_is_not_slow(self):
        self.assertEqual(run_session(slow_from=0, slow_to=0), [])

    def test_lap_not_classified_push_is_not_slow(self):
        for cls_type in ("OUT", "PIT", ""):
            self.assertEqual(run_session(cls_type=cls_type), [], cls_type)

    def test_driver_off_track_status_is_not_slow(self):
        self.assertEqual(run_session(status_after=(195, "STOP")), [])

    def test_checkered_status_still_detects_slow(self):
        self.assertEqual(len(run_session(status_after=(195, "CHECKERED"))), 1)

    def test_race_is_never_slow(self):
        self.assertEqual(run_session(session="race"), [])


if __name__ == "__main__":
    unittest.main()
