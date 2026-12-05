import unittest
from datetime import datetime, timezone

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.driver_pace_processor import DriverPaceProcessor

CT = datetime(2026, 10, 31, 14, 0, tzinfo=timezone.utc)


class LastLapColourAgainstCurrentTests(unittest.TestCase):
    def _make(self):
        bus = SessionMessageBus()
        DriverPaceProcessor(bus, "race").subscribe()
        colours = {}
        for num in ("4", "1", "16"):
            bus.on(f"driverPaceColour:{num}",
                   lambda d, ct, n=num: colours.__setitem__(n, d["colour"]))
        bus.emit("sessionStatus", {"Status": "Started"}, CT)
        return bus, colours

    def _lap(self, bus, num, lap, time):
        bus.emit(f"driverLaps:{num}", {"lastLap": {"lap": lap, "time": time}}, CT)

    def test_faster_time_on_later_lap_takes_purple_from_earlier_lap(self):
        bus, colours = self._make()
        self._lap(bus, "4", 35, "1:30.000")
        self.assertEqual(colours["4"], "purple")
        self._lap(bus, "1", 36, "1:29.700")
        self.assertEqual(colours["1"], "purple")
        self.assertEqual(colours["4"], "green")

    def test_purple_moves_back_when_leader_new_lap_is_slower(self):
        bus, colours = self._make()
        self._lap(bus, "4", 35, "1:30.000")
        self._lap(bus, "1", 35, "1:30.100")
        self._lap(bus, "1", 36, "1:29.700")
        self.assertEqual(colours["4"], "green")
        self._lap(bus, "1", 37, "1:31.000")
        self.assertEqual(colours["4"], "purple")
        self.assertEqual(colours["1"], "yellow")


if __name__ == "__main__":
    unittest.main()
