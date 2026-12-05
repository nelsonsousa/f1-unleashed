import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.telemetry_lap_processor import TelemetryLapProcessor

T0 = datetime(2026, 11, 1, 21, 0, 0, tzinfo=timezone.utc)
CAR = "63"
EXIT_1, RED_ON, CROSS_RED = 5, 40, 53
PIT_IN, RED_OFF, EXIT_2 = 98, 120, 130
CROSS_OUT, CROSS_PUSH, END = 177, 227, 262


def at(t):
    return T0 + timedelta(seconds=t)


def u_at(t):
    if t < EXIT_1:
        return 4.0
    if t <= PIT_IN:
        return 4.0 + 2.0 * (t - EXIT_1)
    if t <= EXIT_2:
        return 190.0 + 0.5 * (t - PIT_IN)
    return 206.0 + 2.0 * (t - EXIT_2)


class RedFlagLaps(unittest.TestCase):
    def setUp(self):
        self.bus = SessionMessageBus()
        self.proc = TelemetryLapProcessor(self.bus, "qualifying", Path("/nonexistent/Qualifying"))
        self.proc._table_loaded = True
        self.proc.subscribe()
        self.laps = {}
        self.started = []
        self.bus.tap(self.capture)

    def capture(self, topic, data, clock_time):
        if topic.startswith(f"telemetryLap:{CAR}:"):
            self.laps[int(topic.rsplit(":", 1)[1])] = data
        elif topic == f"telemetryLapStart:{CAR}":
            self.started.append(data)

    def run_session(self):
        events = {
            0: [("driverStatus:" + CAR, "PIT"), ("trackStatus", {"status": "green"})],
            EXIT_1: [("driverStatus:" + CAR, "TRACK")],
            RED_ON: [("trackStatus", {"status": "red"})],
            PIT_IN: [("driverStatus:" + CAR, "PIT")],
            RED_OFF: [("trackStatus", {"status": "green"})],
            EXIT_2: [("driverStatus:" + CAR, "TRACK")],
        }
        for t in range(0, END + 1):
            for topic, data in events.get(t, []):
                self.bus.emit(topic, data, at(t))
            if t >= EXIT_1:
                u = u_at(t)
                self.bus.emit(f"livePosition:{CAR}", {"dp": u % 100.0, "offsetMs": t * 1000}, at(t))
                self.bus.emit(f"liveTelemetry:{CAR}", {"valid": True, "offsetMs": t * 1000, "speed": 200.0}, at(t))

    def span(self, lap):
        rows = self.laps[lap]
        return rows[0][0] / 1000.0, rows[-1][0] / 1000.0

    def test_crossing_under_red_ends_lap_one(self):
        self.run_session()
        first, last = self.span(1)
        self.assertGreaterEqual(first, EXIT_1)
        self.assertAlmostEqual(last, CROSS_RED, delta=1.5)

    def test_crossing_under_red_does_not_open_a_lap(self):
        self.run_session()
        for lap in (2, 3):
            self.assertGreaterEqual(self.span(lap)[0], EXIT_2, f"telemetry lap {lap}")

    def test_laps_after_restart_keep_timing_numbers(self):
        self.run_session()
        self.assertEqual(sorted(k for k, v in self.laps.items() if v), [1, 2, 3])
        out_first, out_last = self.span(2)
        push_first, push_last = self.span(3)
        self.assertAlmostEqual(out_last, CROSS_OUT, delta=1.5)
        self.assertAlmostEqual(push_first, CROSS_OUT, delta=1.5)
        self.assertAlmostEqual(push_last, CROSS_PUSH, delta=1.5)

    def test_next_lap_start_is_announced_only_at_pit_exit(self):
        self.run_session()
        first_for_two = [s for s in self.started if s["lap"] == 2]
        self.assertTrue(first_for_two)
        self.assertGreaterEqual(first_for_two[0]["t_ms"], EXIT_2 * 1000)

    def test_malformed_track_status_is_ignored(self):
        self.bus.emit("trackStatus", "red", at(0))
        self.assertEqual(self.proc._track_v, [])
        self.assertFalse(self.proc._active)

    def test_inactive_track_status_does_not_activate(self):
        self.bus.emit("trackStatus", {"status": "inactive"}, at(0))
        self.assertFalse(self.proc._active)
        self.assertFalse(self.proc._under_red(5.0))


if __name__ == "__main__":
    unittest.main()
