"""Dashautoselect push lap lag b02ysqwu."""
import unittest
from datetime import datetime, timedelta

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.dashboard_autoselect_processor import DashboardAutoSelectProcessor
from app.processing.processors.timing_processor import TimingProcessor

T0 = datetime(2026, 1, 1, 12, 0, 0)


def _ts(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


class _Harness:
    def __init__(self, session_type="qualifying"):
        self.bus = SessionMessageBus()
        self.timing = TimingProcessor(self.bus, session_type)
        self.auto_select = DashboardAutoSelectProcessor(self.bus, session_type)
        for p in (self.timing, self.auto_select):
            p.subscribe()
        self.picks = []
        self.bus.on("dashAutoSelect", lambda d, ct: self.picks.append((ct, list(d))))
        self.cls_log = []
        self.bus.tap(self._wild)

    def _wild(self, topic, data, clock_time):
        if topic.startswith("driverLapClassification:"):
            self.cls_log.append((clock_time, topic.split(":", 1)[1], dict(data)))


class PushLapLagB02ySqwUTest(unittest.TestCase):

    def test_out_lap_driver_never_shown_as_push_candidate(self):
        h = _Harness()
        bus = h.bus

        bus.emit("sessionStatus", {"Status": "Started"}, _ts(0))
        bus.emit("qualifyingPart", 1, _ts(0))
        bus.emit("sessionInfo", {"sessionStatus": "Started"}, _ts(0))
        bus.emit("standings", {"drivers": [
            {"num": "44", "position": 3},
            {"num": "7", "position": 16},
        ]}, _ts(0))

        bus.emit("driverStatus:44", "TRACK", _ts(0))
        bus.emit("TimingData", {"Lines": {"44": {"NumberOfLaps": 5}}}, _ts(1))
        bus.emit("livePosition:44", {"dp": 55.0}, _ts(2))

        bus.emit("TimingData", {"Lines": {"7": {"PitOut": True, "NumberOfLaps": 3}}}, _ts(1))
        for t, pct in ((3, 10.0), (10, 40.0), (18, 75.0), (23, 97.0)):
            bus.emit("livePosition:7", {"dp": pct}, _ts(t))
            self.assertFalse(
                h.auto_select._push.get("7"),
                f"driver 7 read as PUSH mid-out-lap at track%={pct} (t={t}s) -- "
                "the reported PUSH-flag lag",
            )

        self.assertEqual(
            h.auto_select._push_by_dp(), ["44"],
            "only the genuinely-pushing driver should be a candidate while "
            "driver 7 is still finishing their out lap",
        )

    def test_selection_survives_the_out_lap_to_push_lap_crossing(self):
        h = _Harness()
        bus = h.bus

        bus.emit("sessionStatus", {"Status": "Started"}, _ts(0))
        bus.emit("qualifyingPart", 1, _ts(0))
        bus.emit("sessionInfo", {"sessionStatus": "Started"}, _ts(0))
        bus.emit("standings", {"drivers": [{"num": "7", "position": 16}]}, _ts(0))

        bus.emit("TimingData", {"Lines": {"7": {"PitOut": True, "NumberOfLaps": 3}}}, _ts(1))
        bus.emit("livePosition:7", {"dp": 97.0}, _ts(23))
        self.assertFalse(h.auto_select._push.get("7"))

        bus.emit("TimingData", {"Lines": {"7": {"PitOut": False}}}, _ts(24))
        bus.emit("TimingData", {"Lines": {"7": {"NumberOfLaps": 4}}}, _ts(25))
        bus.emit("livePosition:7", {"dp": 0.5}, _ts(25))

        self.assertTrue(
            h.auto_select._push.get("7"),
            "driver 7 should read as PUSH the instant the new (timed) lap starts",
        )
        cls_types = [t for _, num, d in h.cls_log if num == "7" for t in [d.get("type")]]
        self.assertEqual(
            cls_types, ["OUT", "PUSH"],
            f"expected exactly one OUT->PUSH transition at the S/F crossing, got {cls_types}",
        )

    def test_bundled_pitout_false_and_lap_increment_in_same_message(self):
        h = _Harness()
        bus = h.bus

        bus.emit("sessionStatus", {"Status": "Started"}, _ts(0))
        bus.emit("qualifyingPart", 1, _ts(0))
        bus.emit("sessionInfo", {"sessionStatus": "Started"}, _ts(0))
        bus.emit("standings", {"drivers": [{"num": "7", "position": 16}]}, _ts(0))

        bus.emit("TimingData", {"Lines": {"7": {"PitOut": True, "NumberOfLaps": 3}}}, _ts(1))
        bus.emit("livePosition:7", {"dp": 97.0}, _ts(23))
        self.assertFalse(h.auto_select._push.get("7"))

        bus.emit("TimingData", {"Lines": {"7": {"PitOut": False, "NumberOfLaps": 4}}}, _ts(24))
        bus.emit("livePosition:7", {"dp": 0.5}, _ts(24))

        cls_types = [d.get("type") for _, num, d in h.cls_log if num == "7" and d.get("lap") == 4]
        self.assertEqual(cls_types, ["OUT"], "the lap counter is handled before PitOut=False, so lap 4 is OUT")
        self.assertFalse(h.auto_select._push.get("7"))


if __name__ == "__main__":
    unittest.main()
