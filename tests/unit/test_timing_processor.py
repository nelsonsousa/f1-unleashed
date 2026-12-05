"""Timing processor."""
import unittest
from datetime import datetime, timedelta, timezone

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.timing_processor import TimingProcessor

BASE = datetime(2026, 11, 21, 12, 0, 0, tzinfo=timezone.utc)


class Rig:
    def __init__(self, session="qualifying"):
        self.bus = SessionMessageBus()
        TimingProcessor(self.bus, session).subscribe()
        self.log = []
        self.bus.tap(lambda topic, data, ct: self.log.append((topic, data)))
        self.t = 0
        self.emit("sessionStatus", {"Status": "Started"})
        if session == "qualifying":
            self.emit("qualifyingPart", 1)
        self.log.clear()

    def emit(self, topic, data):
        self.t += 1
        self.bus.emit(topic, data, BASE + timedelta(seconds=self.t))

    def timing(self, num, **fields):
        self.emit("TimingData", {"Lines": {num: fields}})

    def topics(self):
        return [t.split(":")[0] for t, _ in self.log if t != "TimingData"]

    def classes(self, num="1", lap=None):
        return [d["type"] for t, d in self.log
                if t == f"driverLapClassification:{num}" and (lap is None or d["lap"] == lap)]


def first(seq, name):
    return seq.index(name)


class EmissionOrder(unittest.TestCase):
    def boundary_message(self):
        rig = Rig("race")
        rig.timing("1", NumberOfLaps=1, Position="1")
        rig.log.clear()
        rig.timing("1", NumberOfLaps=2, Position="2", GapToLeader="+1.2", IntervalToPositionAhead={"Value": "+1.2"},
                   LastLapTime={"Value": "1:30.000", "PersonalFastest": True},
                   BestLapTime={"Value": "1:30.000", "Lap": 1},
                   Sectors={"0": {"Value": "30.1", "Segments": {"0": {"Status": 2049}}}}, InPit=False)
        return rig.topics()

    def test_ended_lap_topics_precede_driver_laps(self):
        order = self.boundary_message()
        for name in ("driverSectors", "driverMiniSectors", "driverSegments", "driverBestLapColour"):
            if name in order:
                self.assertLess(first(order, name), first(order, "driverLaps"), (name, order))
        self.assertIn("driverSectors", order)
        self.assertIn("driverMiniSectors", order)
        self.assertIn("driverSegments", order)

    def test_new_lap_topics_follow_driver_laps(self):
        order = self.boundary_message()
        for name in ("driverGap", "driverInt", "standings"):
            self.assertIn(name, order)
            self.assertGreater(first(order, name), first(order, "driverLaps"), (name, order))

    def test_gap_then_status_then_standings_after_laps(self):
        rig = Rig("race")
        rig.timing("1", NumberOfLaps=1, Position="1", InPit=True)
        rig.log.clear()
        rig.timing("1", NumberOfLaps=2, Position="2", GapToLeader="+1.2", InPit=False, PitOut=True)
        order = rig.topics()
        self.assertLess(first(order, "driverLaps"), first(order, "driverGap"))
        self.assertLess(first(order, "driverGap"), first(order, "driverStatus"))
        self.assertLess(first(order, "driverStatus"), first(order, "standings"))


class StatusBelongsToTheNewLap(unittest.TestCase):
    def test_out_in_the_boundary_message_classifies_the_new_lap_and_pit_lap_stays_pit(self):
        rig = Rig("qualifying")
        rig.timing("11", NumberOfLaps=2)
        rig.timing("11", InPit=True)
        rig.timing("11", NumberOfLaps=3, PitOut=True, InPit=False)
        self.assertEqual(rig.classes("11", lap=2), ["PIT"])
        self.assertEqual(rig.classes("11", lap=3), ["OUT"])

    def test_first_lap_out_is_the_first_classification_of_that_lap(self):
        rig = Rig("qualifying")
        rig.timing("11", InPit=True)
        rig.timing("11", NumberOfLaps=1, PitOut=True, InPit=False)
        self.assertEqual(rig.classes("11", lap=1), ["OUT"])

    def test_out_is_never_applied_to_a_lap_already_classified_pit(self):
        rig = Rig("qualifying")
        rig.timing("11", NumberOfLaps=2)
        rig.timing("11", InPit=True)
        rig.timing("11", PitOut=True, InPit=False)
        self.assertEqual(rig.classes("11", lap=2), ["PIT"])

    def test_out_lap_then_track_then_new_lap_is_push(self):
        rig = Rig("qualifying")
        rig.timing("11", InPit=True)
        rig.timing("11", NumberOfLaps=1, PitOut=True, InPit=False)
        rig.timing("11", PitOut=False)
        rig.timing("11", NumberOfLaps=2)
        self.assertEqual(rig.classes("11", lap=1), ["OUT"])
        self.assertEqual(rig.classes("11", lap=2), ["PUSH"])


class SegmentsFeed(unittest.TestCase):
    def test_segments_are_emitted_unsuppressed_for_telemetry_lap(self):
        rig = Rig("qualifying")
        rig.timing("1", Sectors={"0": {"Segments": [{"Status": 0}, {"Status": 0}]},
                                 "1": {"Segments": [{"Status": 0}]}, "2": {"Segments": [{"Status": 0}]}})
        rig.log.clear()
        rig.timing("1", Sectors={"0": {"Segments": {"1": {"Status": 2049}}}})
        got = [d for t, d in rig.log if t == "driverSegments:1"]
        self.assertEqual(got, [{"counts": {}, "updates": [[0, 1, True]]}])

    def test_segment_counts_are_reported_when_the_segment_list_arrives(self):
        rig = Rig("qualifying")
        rig.timing("1", Sectors={"0": {"Segments": [{"Status": 0}, {"Status": 0}, {"Status": 0}]}})
        got = [d for t, d in rig.log if t == "driverSegments:1"]
        self.assertEqual(got[0]["counts"], {0: 3})


class PitStateRules(unittest.TestCase):
    def test_in_pit_and_pit_out_both_true_is_ignored(self):
        rig = Rig("qualifying")
        rig.timing("11", NumberOfLaps=2)
        rig.timing("11", InPit=True, PitOut=True)
        self.assertEqual([d for t, d in rig.log if t == "driverStatus:11"], [])
        self.assertEqual(rig.classes("11"), [])

    def test_pit_out_before_the_lap_counter_gives_out_on_the_new_lap(self):
        rig = Rig("qualifying")
        rig.timing("11", NumberOfLaps=2)
        rig.timing("11", InPit=True)
        rig.timing("11", PitOut=True, InPit=False)
        self.assertEqual(rig.classes("11", lap=2), ["PIT"])
        rig.timing("11", NumberOfLaps=3)
        self.assertEqual(rig.classes("11", lap=3), ["OUT"])

    def test_lap_counter_before_pit_out_gives_out_when_pit_out_arrives(self):
        rig = Rig("qualifying")
        rig.timing("11", NumberOfLaps=2)
        rig.timing("11", InPit=True)
        rig.timing("11", NumberOfLaps=3)
        self.assertEqual(rig.classes("11", lap=3), [])
        rig.timing("11", PitOut=True, InPit=False)
        self.assertEqual(rig.classes("11", lap=3), ["OUT"])

    def test_s_f_crossing_on_track_is_push(self):
        rig = Rig("qualifying")
        rig.timing("11", InPit=True)
        rig.timing("11", InPit=False, PitOut=True)
        rig.timing("11", PitOut=False)
        rig.timing("11", InPit=False, PitOut=False, NumberOfLaps=3)
        self.assertEqual(rig.classes("11", lap=3), ["PUSH"])


class RaceFinish(unittest.TestCase):
    def test_in_a_race_the_crossing_after_the_chequered_flag_ends_a_lap_and_starts_none(self):
        rig = Rig("race")
        for num, pos in (("1", "1"), ("2", "2")):
            rig.timing(num, InPit=True, Position=pos)
            rig.timing(num, InPit=False)
        rig.timing("1", NumberOfLaps=1)
        rig.timing("2", NumberOfLaps=1)
        self.assertEqual(rig.classes("2", lap=2), ["PUSH"])
        rig.emit("trackStatus", {"status": "finished"})
        rig.timing("2", NumberOfLaps=2)
        self.assertEqual(rig.classes("2", lap=3), [])
        rig.timing("1", NumberOfLaps=2)
        self.assertEqual(rig.classes("1", lap=3), [])

    def test_in_qualifying_the_crossing_after_the_chequered_flag_ends_a_lap_and_starts_none(self):
        rig = Rig("qualifying")
        rig.timing("1", InPit=True, Position="1")
        rig.timing("1", InPit=False, PitOut=True)
        rig.timing("1", PitOut=False)
        rig.timing("1", NumberOfLaps=2)
        rig.emit("trackStatus", {"status": "finished"})
        rig.timing("1", NumberOfLaps=3)
        self.assertEqual(rig.classes("1", lap=3), [])


class FlagsAtTheLine(unittest.TestCase):
    def started(self, session="qualifying"):
        rig = Rig(session)
        rig.timing("1", InPit=True, Position="1")
        rig.timing("1", InPit=False, PitOut=True)
        rig.timing("1", PitOut=False)
        rig.timing("1", NumberOfLaps=2)
        return rig

    def test_a_crossing_under_a_red_flag_ends_a_lap_and_starts_none(self):
        rig = self.started()
        rig.emit("trackStatus", {"status": "red"})
        rig.timing("1", NumberOfLaps=3)
        self.assertEqual(rig.classes("1", lap=3), [])

    def test_the_crossing_after_the_red_flag_is_lifted_starts_a_lap(self):
        rig = self.started()
        rig.emit("trackStatus", {"status": "red"})
        rig.emit("trackStatus", {"status": "green"})
        rig.timing("1", NumberOfLaps=3)
        self.assertEqual(rig.classes("1", lap=3), ["PUSH"])

    def test_green_and_safety_car_crossings_start_a_lap(self):
        for status in ("green", "sc", "vsc"):
            rig = self.started()
            rig.emit("trackStatus", {"status": status})
            rig.timing("1", NumberOfLaps=3)
            self.assertEqual(rig.classes("1", lap=3), ["PUSH"], status)

    def test_a_race_crossing_under_red_starts_no_lap(self):
        rig = Rig("race")
        rig.timing("1", InPit=True, Position="1")
        rig.timing("1", InPit=False)
        rig.timing("1", NumberOfLaps=1)
        rig.emit("trackStatus", {"status": "red"})
        rig.timing("1", NumberOfLaps=2)
        self.assertEqual(rig.classes("1", lap=3), [])


if __name__ == "__main__":
    unittest.main()
