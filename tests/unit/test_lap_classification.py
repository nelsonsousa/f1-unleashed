"""Lap classification."""
import unittest
from datetime import datetime, timedelta, timezone

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.timing_processor import TimingProcessor

BASE = datetime(2026, 11, 20, 12, 0, 0, tzinfo=timezone.utc)
SESSIONS = ("practice", "qualifying", "race")


class Rig:
    def __init__(self, session="practice"):
        self.bus = SessionMessageBus()
        TimingProcessor(self.bus, session).subscribe()
        self.got = []
        self.bus.on("driverLapClassification:*", lambda num, d, ct: self.got.append((num, dict(d))))
        self.t = 0

    def emit(self, topic, data):
        self.t += 1
        self.bus.emit(topic, data, BASE + timedelta(seconds=self.t))

    def status(self, s, num="1"):
        self.emit(f"driverStatus:{num}", s)

    def lap(self, n, num="1"):
        self.emit(f"driverLaps:{num}", {"currentLap": n})

    def types(self, lap=None, num="1"):
        return [d["type"] for n, d in self.got if n == num and (lap is None or d["lap"] == lap)]


class NewLap(unittest.TestCase):
    def test_new_lap_while_track_is_push_in_every_session_type(self):
        for session in SESSIONS:
            rig = Rig(session)
            rig.status("TRACK")
            rig.lap(2)
            self.assertEqual(rig.got, [("1", {"lap": 2, "trackPct": 0.0, "type": "PUSH"})], session)

    def test_new_lap_under_any_other_status_emits_nothing(self):
        for status in ("PIT", "STOP", "RET", "DSQ", "ELIMINATED"):
            for session in SESSIONS:
                rig = Rig(session)
                rig.status(status)
                rig.got.clear()
                rig.lap(2)
                self.assertEqual(rig.got, [], (status, session))

    def test_new_lap_with_no_status_known_emits_nothing(self):
        rig = Rig()
        rig.lap(2)
        self.assertEqual(rig.got, [])

    def test_same_lap_repeated_emits_once(self):
        rig = Rig()
        rig.status("TRACK")
        rig.lap(1)
        rig.lap(1)
        rig.lap(2)
        self.assertEqual([(d["lap"], d["type"]) for _n, d in rig.got], [(1, "PUSH"), (2, "PUSH")])

    def test_stale_track_status_is_not_used_after_a_later_status(self):
        rig = Rig()
        rig.status("TRACK")
        rig.lap(1)
        rig.status("STOP")
        rig.got.clear()
        rig.lap(2)
        self.assertEqual(rig.got, [])

    def test_driver_laps_without_current_lap_emit_nothing(self):
        rig = Rig()
        rig.status("TRACK")
        rig.emit("driverLaps:1", {"lastLap": {"lap": 1, "time": "1:30.000"}})
        rig.emit("driverLaps:1", None)
        self.assertEqual(rig.got, [])


class StatusChange(unittest.TestCase):
    def running(self, status):
        rig = Rig()
        rig.status(status)
        rig.lap(1)
        rig.got.clear()
        return rig

    def test_pit_status_makes_the_current_lap_pit(self):
        rig = self.running("TRACK")
        rig.status("PIT")
        self.assertEqual(rig.got, [("1", {"lap": 1, "trackPct": None, "type": "PIT"})])

    def test_out_status_makes_the_current_lap_out_after_a_lap_started_in_the_pit(self):
        for session in SESSIONS:
            rig = Rig(session)
            rig.status("PIT")
            rig.lap(2)
            self.assertEqual(rig.got, [])
            rig.status("OUT")
            self.assertEqual(rig.got, [("1", {"lap": 2, "trackPct": None, "type": "OUT"})], session)

    def test_repeated_pit_or_out_emits_once(self):
        rig = self.running("TRACK")
        rig.status("PIT")
        rig.status("PIT")
        self.assertEqual(rig.types(1), ["PIT"])
        rig = self.running("PIT")
        rig.status("OUT")
        rig.status("OUT")
        self.assertEqual(rig.types(1), ["OUT"])

    def test_track_and_other_statuses_change_nothing(self):
        for status in ("TRACK", "STOP", "RET", "DSQ", "ELIMINATED"):
            rig = self.running("OUT")
            rig.status(status)
            self.assertEqual(rig.got, [], status)

    def test_status_before_the_first_lap_emits_nothing(self):
        rig = Rig()
        rig.status("PIT")
        rig.status("OUT")
        rig.status("TRACK")
        self.assertEqual(rig.got, [])

    def test_non_string_status_is_ignored(self):
        rig = self.running("TRACK")
        rig.emit("driverStatus:1", None)
        rig.emit("driverStatus:1", {"x": 1})
        self.assertEqual(rig.got, [])


class Independence(unittest.TestCase):
    def test_drivers_are_independent(self):
        rig = Rig()
        rig.status("TRACK", "2")
        rig.status("PIT", "1")
        rig.lap(1, "1")
        rig.lap(1, "2")
        rig.status("OUT", "1")
        self.assertEqual((rig.types(num="1"), rig.types(num="2")), (["OUT"], ["PUSH"]))

    def test_other_topics_change_nothing(self):
        rig = Rig()
        rig.status("TRACK")
        rig.lap(1)
        rig.got.clear()
        rig.emit("currentTyre:1", {"compound": "WET"})
        rig.emit("livePosition:1", {"valid": True, "dp": 50.0, "offsetMs": 1000})
        rig.emit("liveTelemetry:1", {"valid": True, "speed": 10.0, "offsetMs": 1000})
        self.assertEqual(rig.got, [])


class FinalClassifications(unittest.TestCase):
    def test_a_pit_lap_is_never_reclassified(self):
        rig = Rig()
        rig.status("TRACK")
        rig.lap(2)
        rig.status("PIT")
        rig.status("OUT")
        self.assertEqual(rig.types(2), ["PUSH", "PIT"])

    def test_out_is_only_ever_a_first_classification(self):
        rig = Rig()
        rig.status("TRACK")
        rig.lap(2)
        rig.status("OUT")
        self.assertEqual(rig.types(2), ["PUSH"])


class CheckeredStartsNoLap(unittest.TestCase):
    def test_new_lap_while_checkered_emits_nothing_in_every_session_type(self):
        for session in SESSIONS:
            rig = Rig(session)
            rig.status("CHECKERED")
            rig.lap(2)
            self.assertEqual(rig.got, [], session)


class OutAndPitSequence(unittest.TestCase):
    def test_new_lap_while_out_is_out(self):
        for session in SESSIONS:
            rig = Rig(session)
            rig.status("PIT")
            rig.status("OUT")
            rig.lap(1)
            self.assertEqual(rig.types(1), ["OUT"], session)

    def test_out_seen_before_the_lap_counter_waits_for_the_new_lap(self):
        rig = Rig()
        rig.status("TRACK")
        rig.lap(2)
        rig.status("PIT")
        rig.status("OUT")
        self.assertEqual(rig.types(2), ["PUSH", "PIT"])
        rig.lap(3)
        self.assertEqual(rig.types(3), ["OUT"])

    def test_out_seen_after_the_lap_counter_classifies_the_new_empty_lap(self):
        rig = Rig()
        rig.status("TRACK")
        rig.lap(2)
        rig.status("PIT")
        rig.lap(3)
        self.assertEqual(rig.types(3), [])
        rig.status("OUT")
        self.assertEqual(rig.types(3), ["OUT"])


class SlowLap(unittest.TestCase):
    def test_slow_lap_for_the_current_push_lap_is_slow(self):
        rig = Rig("qualifying")
        rig.status("TRACK")
        rig.lap(2)
        rig.emit("slowLap:1:2", {"trackPct": 41.5})
        self.assertEqual(rig.got[-1], ("1", {"lap": 2, "trackPct": 41.5, "type": "SLOW"}))

    def test_slow_lap_for_another_lap_or_a_non_push_lap_is_ignored(self):
        rig = Rig("qualifying")
        rig.status("TRACK")
        rig.lap(2)
        rig.emit("slowLap:1:1", {"trackPct": 10.0})
        rig.status("PIT")
        rig.emit("slowLap:1:2", {"trackPct": 10.0})
        self.assertEqual(rig.types(2), ["PUSH", "PIT"])


if __name__ == "__main__":
    unittest.main()
