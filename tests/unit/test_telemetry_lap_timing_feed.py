"""Telemetry lap timing feed."""
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.telemetry_lap_processor import TelemetryLapProcessor

T0 = datetime(2026, 11, 21, 12, 0, 0, tzinfo=timezone.utc)
CAR = "63"


def at(t):
    return T0 + timedelta(seconds=t)


def make():
    bus = SessionMessageBus()
    proc = TelemetryLapProcessor(bus, "qualifying", Path("/nonexistent/Qualifying"))
    proc._table_loaded = True
    proc.subscribe()
    return bus, proc


class LapBoundary(unittest.TestCase):
    def test_a_higher_current_lap_is_a_wrap(self):
        bus, proc = make()
        bus.emit(f"driverLaps:{CAR}", {"currentLap": 3}, at(0))
        bus.emit(f"driverLaps:{CAR}", {"currentLap": 3, "bestLap": None}, at(1))
        self.assertEqual(len(proc._car(CAR).wraps), 0)
        bus.emit(f"driverLaps:{CAR}", {"currentLap": 4}, at(10))
        self.assertEqual(len(proc._car(CAR).wraps), 1)

    def test_the_first_current_lap_seen_is_not_a_wrap(self):
        bus, proc = make()
        bus.emit(f"driverLaps:{CAR}", {"currentLap": 7}, at(0))
        self.assertEqual(len(proc._car(CAR).wraps), 0)


class Segments(unittest.TestCase):
    def test_counts_then_a_lit_segment_becomes_a_hint(self):
        bus, proc = make()
        bus.emit(f"driverSegments:{CAR}", {"counts": {0: 2, 1: 2, 2: 2}, "updates": []}, at(0))
        self.assertEqual(proc._counts, [2, 2, 2])
        bus.emit(f"driverSegments:{CAR}", {"counts": {}, "updates": [[1, 1, True]]}, at(1))
        self.assertEqual(proc._car(CAR).hints[-1][1], 3)

    def test_an_update_beyond_the_segment_count_is_a_conflict_not_a_hint(self):
        bus, proc = make()
        bus.emit(f"driverSegments:{CAR}", {"counts": {0: 2, 1: 2, 2: 2}, "updates": []}, at(0))
        bus.emit(f"driverSegments:{CAR}", {"counts": {}, "updates": [[0, 5, True]]}, at(1))
        self.assertEqual(proc._car(CAR).hints, [])
        self.assertEqual(proc._count_conflicts, 1)


if __name__ == "__main__":
    unittest.main()
