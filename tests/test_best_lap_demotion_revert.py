import unittest
from datetime import datetime, timezone

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.timing_processor import TimingProcessor

CT = datetime(2026, 7, 17, 15, 30, tzinfo=timezone.utc)
NUM = "44"


class BestLapDemotionRevert(unittest.TestCase):
    def _make(self, session_type="practice"):
        bus = SessionMessageBus()
        proc = TimingProcessor(bus, session_type)
        proc.subscribe()
        bus.emit("sessionStatus", {"Status": "Started"}, CT)
        return bus, proc

    def _lap(self, bus, nol, time_str, personal_fastest):
        """Lap."""
        bus.emit("TimingData", {"Lines": {NUM: {
            "NumberOfLaps": nol,
            "LastLapTime": {"Value": time_str, "PersonalFastest": personal_fastest},
        }}}, CT)

    def _best_time(self, proc):
        b = proc._laps._best.get(NUM)
        return b and b["time"]

    def _drive_to_demotion(self, bus, proc):
        """Drive to demotion."""
        self._lap(bus, 3, "1:48.642", True)
        self._lap(bus, 7, "1:46.691", True)
        self._lap(bus, 10, "1:47.061", False)
        self.assertEqual(self._best_time(proc), "1:46.691", "setup: 1:46.691 is best")
        bus.emit("TimingData", {"Lines": {NUM: {
            "BestLapTime": {"Value": "1:47.061"}}}}, CT)
        self.assertEqual(self._best_time(proc), "1:47.061",
                         "setup: we follow F1's demotion")

    def test_revert_to_a_faster_best_is_followed(self):
        bus, proc = self._make()
        self._drive_to_demotion(bus, proc)
        bus.emit("TimingData", {"Lines": {NUM: {
            "BestLapTime": {"Value": "1:46.691"}}}}, CT)
        self.assertEqual(self._best_time(proc), "1:46.691",
                         "F1 reverted its own demotion; the best must follow")
        self.assertEqual(proc._laps._best[NUM]["lap"], 6, "and point at the lap that set it")

    def test_revert_emits_the_corrected_best(self):
        bus, proc = self._make()
        seen = []
        bus.on(f"driverLaps:{NUM}", lambda d, ct: seen.append(d))
        self._drive_to_demotion(bus, proc)
        seen.clear()
        bus.emit("TimingData", {"Lines": {NUM: {
            "BestLapTime": {"Value": "1:46.691"}}}}, CT)
        bests = [s["bestLap"]["time"] for s in seen
                 if isinstance(s.get("bestLap"), dict)]
        self.assertIn("1:46.691", bests, "corrected best must be emitted")

    def test_faster_value_for_a_lap_never_driven_is_refused(self):
        bus, proc = self._make()
        self._drive_to_demotion(bus, proc)
        bus.emit("TimingData", {"Lines": {NUM: {
            "BestLapTime": {"Value": "1:40.000"}}}}, CT)
        self.assertEqual(self._best_time(proc), "1:47.061",
                         "a time matching no recorded lap must be ignored")

    def test_normal_improvement_still_flows_through_personalfastest(self):
        bus, proc = self._make()
        self._lap(bus, 3, "1:48.642", True)
        self._lap(bus, 7, "1:46.691", True)
        self.assertEqual(self._best_time(proc), "1:46.691")
        self.assertEqual(proc._laps._best[NUM]["lap"], 6)

    def test_demotion_to_a_slower_lap_still_applies(self):
        bus, proc = self._make()
        self._drive_to_demotion(bus, proc)

    def test_quali_revert_only_adopts_a_lap_from_the_current_part(self):
        bus, proc = self._make("qualifying")
        bus.emit("qualifyingPart", 1, CT)
        self._lap(bus, 3, "1:48.642", True)
        self._lap(bus, 7, "1:46.691", True)
        bus.emit("qualifyingPart", 2, CT)
        self._lap(bus, 10, "1:47.061", True)
        self.assertEqual(self._best_time(proc), "1:47.061")
        bus.emit("TimingData", {"Lines": {NUM: {
            "BestLapTime": {"Value": "1:46.691"}}}}, CT)
        self.assertEqual(self._best_time(proc), "1:47.061",
                         "a prior-part best must not be re-adopted in the new part")


if __name__ == "__main__":
    unittest.main()
