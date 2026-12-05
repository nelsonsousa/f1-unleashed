"""Lap timing resend overwrite."""
import unittest
from datetime import datetime, timezone

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.timing_processor import TimingProcessor


class LapTimingResendOverwriteTests(unittest.TestCase):
    def _make(self, session_type="qualifying"):
        bus = SessionMessageBus()
        proc = TimingProcessor(bus, session_type)
        proc.subscribe()
        emitted = {}

        def _capture(num):
            def _cb(d, ct):
                emitted[num] = d
            return _cb

        for num in ("31", "7"):
            bus.on(f"driverLaps:{num}", _capture(num))
        ct = datetime(2026, 7, 26, 15, 0, tzinfo=timezone.utc)
        bus.emit("sessionStatus", {"Status": "Started"}, ct)
        return bus, emitted, ct

    def test_post_session_resend_does_not_overwrite_completed_lap(self):
        bus, emitted, ct = self._make("qualifying")
        num = "31"

        bus.emit("TimingData", {"Lines": {num: {
            "NumberOfLaps": 6,
            "LastLapTime": {"Value": "1:47.801", "PersonalFastest": True},
        }}}, ct)
        last = emitted[num]["lastLap"]
        self.assertEqual(last["lap"], 5)
        self.assertEqual(last["time"], "1:47.801")
        self.assertTrue(last["personalBest"])

        bus.emit("TimingData", {"Lines": {num: {
            "LastLapTime": {"Value": "3:01.108"},
        }}}, ct)
        bus.emit("TimingData", {"Lines": {num: {
            "LastLapTime": {"Value": "4:33.917"},
        }}}, ct)

        bus.emit("TimingData", {"Lines": {num: {
            "NumberOfLaps": 6,
        }}}, ct)

        last = emitted[num]["lastLap"]
        self.assertEqual(
            last["time"], "1:47.801",
            "resend with an unchanged NumberOfLaps must not overwrite the "
            "already-completed lap 5 time with a stale in-progress value",
        )
        self.assertEqual(last["lap"], 5)
        self.assertTrue(
            last["personalBest"],
            "the personal-best flag on the completed lap must survive a "
            "no-op resend",
        )

    def test_second_standalone_before_advance_is_not_lost(self):
        bus, emitted, ct = self._make("qualifying")
        num = "7"

        bus.emit("TimingData", {"Lines": {num: {
            "NumberOfLaps": 3,
            "LastLapTime": {"Value": "1:30.000"},
        }}}, ct)

        bus.emit("TimingData", {"Lines": {num: {
            "LastLapTime": {"Value": "1:31.000"},
        }}}, ct)
        bus.emit("TimingData", {"Lines": {num: {
            "LastLapTime": {"Value": "1:32.000"},
        }}}, ct)

        bus.emit("TimingData", {"Lines": {num: {"NumberOfLaps": 4}}}, ct)
        self.assertEqual(
            emitted[num]["lastLap"]["time"], "1:31.000",
            "the first standalone LastLapTime must not have been silently "
            "displaced by the second",
        )
        self.assertEqual(emitted[num]["lastLap"]["lap"], 3)

        bus.emit("TimingData", {"Lines": {num: {"NumberOfLaps": 5}}}, ct)
        self.assertEqual(
            emitted[num]["lastLap"]["time"], "1:32.000",
            "the second standalone LastLapTime must still be available for "
            "the next genuine lap advance",
        )
        self.assertEqual(emitted[num]["lastLap"]["lap"], 4)


class LapTimingChangedBranchCoverageTests(unittest.TestCase):

    def _make(self, session_type="qualifying"):
        bus = SessionMessageBus()
        proc = TimingProcessor(bus, session_type)
        proc.subscribe()
        emitted = {}
        bus.on("driverLaps:9", lambda d, ct: emitted.__setitem__("9", d))
        ct = datetime(2026, 7, 26, 15, 0, tzinfo=timezone.utc)
        bus.emit("sessionStatus", {"Status": "Started"}, ct)
        return bus, emitted, ct

    def test_genuine_advance_with_no_time_data_falls_through(self):
        bus, emitted, ct = self._make()
        bus.emit("TimingData", {"Lines": {"9": {"NumberOfLaps": 2}}}, ct)
        self.assertIsNone(emitted["9"]["lastLap"])

    def test_out_lap_standalone_time_is_queued_not_applied_immediately(self):
        bus, emitted, ct = self._make()
        bus.emit("TimingData", {"Lines": {"9": {"NumberOfLaps": 2}}}, ct)
        bus.emit("TimingData", {"Lines": {"9": {
            "LastLapTime": {"Value": "1:33.500"},
        }}}, ct)
        self.assertIsNone(emitted["9"]["lastLap"])
        bus.emit("TimingData", {"Lines": {"9": {"NumberOfLaps": 3}}}, ct)
        self.assertEqual(emitted["9"]["lastLap"]["lap"], 2)
        self.assertEqual(emitted["9"]["lastLap"]["time"], "1:33.500")


if __name__ == "__main__":
    unittest.main()
