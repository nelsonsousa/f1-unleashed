"""1082 autoselect wet laps."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.dashboard_autoselect_processor import DashboardAutoSelectProcessor

FIX = Path(__file__).resolve().parent / "fixtures" / "wet_q" / "autoselect_wet_q_slice.json"
T0 = datetime(2026, 11, 7, 17, 0, 0, tzinfo=timezone.utc)


def at(s):
    return T0 + timedelta(seconds=s)


class WetAutoSelectRealData(unittest.TestCase):
    def _replay(self):
        bus = SessionMessageBus()
        DashboardAutoSelectProcessor(bus, "qualifying").subscribe()
        picks, cls_now, cls_at_pick = [], {}, []
        bus.on("dashAutoSelect", lambda d, ct: (picks.append((int((ct - T0).total_seconds() * 1000), list(d))),
                                                cls_at_pick.append(dict(cls_now))))
        for off, topic, data in json.loads(FIX.read_text()):
            if topic.startswith("driverLapClassification:"):
                cls_now[topic.split(":")[1]] = data["type"]
            bus.emit(topic, data, T0 + timedelta(milliseconds=off))
        return picks, cls_at_pick

    def test_fixture_has_only_wet_flying_laps_no_push_laps(self):
        types = {d["type"] for _o, t, d in json.loads(FIX.read_text()) if t.startswith("driverLapClassification:")}
        self.assertIn("WET", types)
        self.assertNotIn("PUSH", types)

    def test_wet_q_slice_follows_cars_on_wet_laps(self):
        picks, _ = self._replay()
        self.assertTrue(any(p for _t, p in picks), f"no non-empty pick in {picks}")

    def test_wet_q_slice_first_picks_are_the_wet_lap_drivers_recorded_in_the_slice(self):
        picks, _ = self._replay()
        nonempty = [p for _t, p in picks if p]
        self.assertGreaterEqual(len(nonempty), 2, picks)
        self.assertEqual(nonempty[0], ["77"])
        self.assertEqual(nonempty[1], ["11", "77"])

    def test_every_picked_driver_is_on_a_wet_lap_never_out_or_pit(self):
        picks, cls_at_pick = self._replay()
        self.assertTrue(any(p for _t, p in picks))
        for (_t, pair), cls in zip(picks, cls_at_pick):
            for num in pair:
                self.assertEqual(cls.get(num), "WET", f"{num} picked while class {cls.get(num)}")


class AutoSelectClassGate(unittest.TestCase):
    """Auto select class gate."""

    def _picks(self, cls_sequence):
        bus = SessionMessageBus()
        DashboardAutoSelectProcessor(bus, "qualifying").subscribe()
        picks = []
        bus.on("dashAutoSelect", lambda d, ct: picks.append(list(d)))
        bus.emit("qualifyingPart", 1, at(0))
        bus.emit("sessionInfo", {"sessionStatus": "Started"}, at(0))
        bus.emit("standings", {"drivers": [{"num": "44", "position": 1}, {"num": "7", "position": 2}]}, at(0))
        bus.emit("driverStatus:44", "TRACK", at(0))
        t = 1
        for kind in cls_sequence:
            bus.emit("driverLapClassification:44", {"lap": t, "type": kind}, at(t))
            for k in range(8):
                bus.emit("livePosition:44", {"dp": 20.0 + k, "valid": True}, at(t + k))
            t += 9
        return picks

    def test_wet_lap_with_valid_position_is_a_candidate(self):
        self.assertIn(["44"], self._picks(["WET"]))

    def test_push_lap_with_valid_position_is_a_candidate_dry_regression(self):
        self.assertIn(["44"], self._picks(["PUSH"]))

    def test_out_lap_is_not_a_candidate(self):
        self.assertNotIn(["44"], self._picks(["OUT"]))

    def test_pit_lap_is_not_a_candidate(self):
        self.assertNotIn(["44"], self._picks(["PIT"]))

    def test_slow_lap_is_not_a_candidate(self):
        self.assertNotIn(["44"], self._picks(["SLOW"]))

    def test_wet_lap_followed_by_checkered_is_dropped_from_the_pair(self):
        picks = self._picks(["WET", "CHECKERED"])
        self.assertIn(["44"], picks)
        self.assertEqual(picks[-1], [])


if __name__ == "__main__":
    unittest.main()
