"""Eliminated driver best lap restore emit."""
import unittest
from datetime import datetime, timezone

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.timing_processor import TimingProcessor

CT = datetime(2026, 8, 22, 14, 0, tzinfo=timezone.utc)
NUM = "44"


class EliminatedDriverBestLapEmitTests(unittest.TestCase):
    def _make(self):
        bus = SessionMessageBus()
        proc = TimingProcessor(bus, "qualifying")
        proc.subscribe()
        emitted = []
        bus.on(f"driverLaps:{NUM}", lambda d, ct: emitted.append(d))
        bus.emit("sessionStatus", {"Status": "Started"}, CT)
        bus.emit("qualifyingPart", 1, CT)
        return bus, proc, emitted

    def test_best_lap_is_reemitted_when_driver_is_newly_knocked_out(self):
        bus, proc, emitted = self._make()

        bus.emit("TimingData", {"Lines": {NUM: {
            "NumberOfLaps": 3,
            "LastLapTime": {"Value": "1:20.000", "PersonalFastest": True},
        }}}, CT)
        self.assertEqual(proc._laps._best[NUM]["time"], "1:20.000",
                         "setup: best lap recorded internally")
        self.assertTrue(emitted, "setup: the best lap was broadcast when it was set")
        emitted.clear()

        bus.emit("TimingData", {"Lines": {NUM: {
            "KnockedOut": True,
        }}}, CT)

        self.assertTrue(
            emitted,
            "the driver's best lap must be re-broadcast (driverLaps:{num}) "
            "immediately as part of the knock-out transition, not deferred "
            "until the next qualifyingPart change",
        )
        bests = [e["bestLap"]["time"] for e in emitted
                 if isinstance(e.get("bestLap"), dict)]
        self.assertIn(
            "1:20.000", bests,
            "the emitted payload must carry the driver's best lap time",
        )

    def test_best_lap_reappears_at_the_next_part_change_not_a_regression(self):
        bus, proc, emitted = self._make()
        bus.emit("TimingData", {"Lines": {NUM: {
            "NumberOfLaps": 3,
            "LastLapTime": {"Value": "1:20.000", "PersonalFastest": True},
        }}}, CT)
        bus.emit("TimingData", {"Lines": {NUM: {"KnockedOut": True}}}, CT)
        emitted.clear()

        bus.emit("qualifyingPart", 2, CT)

        bests = [e["bestLap"]["time"] for e in emitted
                 if isinstance(e.get("bestLap"), dict)]
        self.assertIn("1:20.000", bests,
                      "the frozen best lap is (eventually) re-emitted at the "
                      "next part boundary")


if __name__ == "__main__":
    unittest.main()
