import math
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import numpy as np

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.live_position_processor import LivePositionProcessor

MODULE = "app.processing.processors.live_position_processor"
T0 = datetime(2026, 10, 28, 10, 0, 0, tzinfo=timezone.utc)
CALIBRATION = {"rotation_deg": 0.0, "scale": 1.0, "tx": 0.0, "ty": 0.0}
R = 300.0


def circle():
    ang = np.arange(360) * 2.0 * math.pi / 360
    return np.column_stack([R * np.cos(ang), R * np.sin(ang)])


def at(ms):
    return T0 + timedelta(milliseconds=ms)


def raw(angle, lateral=0.0):
    r = R + lateral
    return {"X": r * math.cos(angle) * 10.0, "Y": r * math.sin(angle) * 10.0, "Z": 1}


class Rig:
    def __init__(self, points=None):
        self.bus = SessionMessageBus()
        self.seen = []
        self.bus.tap(lambda topic, data, ct: self.seen.append((topic, data)))
        pts = circle() if points is None else points
        self.patch = mock.patch(MODULE + ".load_centreline_points_m", return_value=pts)
        self.patch.start()
        LivePositionProcessor(self.bus, "practice", Path("/nonexistent")).subscribe()

    def calibrate(self, ms=0):
        self.bus.emit("trackCalibration", dict(CALIBRATION), at(ms))

    def pos(self, num, ms, entry):
        self.bus.emit("Position.z", {"Position": [{"Entries": {num: entry}}]}, at(ms))

    def rows(self, num):
        return [d for t, d in self.seen if t == f"livePosition:{num}"]

    def statuses(self, num):
        return [d for t, d in self.seen if t == f"positionStatus:{num}"]

    def close(self):
        self.patch.stop()


class Rows(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.addCleanup(self.rig.close)

    def test_no_row_before_the_calibration_arrives(self):
        self.rig.pos("44", 1000, raw(1.0))
        self.assertEqual(self.rig.rows("44"), [])

    def test_row_has_exactly_the_published_keys(self):
        self.rig.calibrate()
        self.rig.pos("44", 1000, raw(1.0))
        self.assertEqual(set(self.rig.rows("44")[0]),
                         {"offsetMs", "x", "y", "dp", "mdp", "lastGoodMs", "freshnessMs", "valid"})

    def test_dp_is_percent_of_the_lap(self):
        self.rig.calibrate()
        self.rig.pos("44", 1000, raw(math.pi / 2))
        self.assertAlmostEqual(self.rig.rows("44")[0]["dp"], 25.0, delta=0.05)

    def test_a_car_beyond_the_band_gets_mdp_only(self):
        self.rig.calibrate()
        self.rig.pos("44", 1000, raw(1.0, lateral=20.0))
        row = self.rig.rows("44")[0]
        self.assertIsNone(row["dp"])
        self.assertIsNotNone(row["mdp"])

    def test_a_car_beyond_100_m_gets_no_progress(self):
        self.rig.calibrate()
        self.rig.pos("44", 1000, raw(1.0, lateral=150.0))
        row = self.rig.rows("44")[0]
        self.assertTrue(row["valid"])
        self.assertIsNone(row["dp"])
        self.assertIsNone(row["mdp"])

    def test_zero_zero_is_invalid(self):
        self.rig.calibrate()
        self.rig.pos("44", 1000, {"X": 0, "Y": 0, "Z": 0})
        self.assertFalse(self.rig.rows("44")[0]["valid"])

    def test_car_numbers_above_99_emit_nothing(self):
        self.rig.calibrate()
        self.rig.pos("100", 1000, raw(1.0))
        self.assertEqual(self.rig.rows("100"), [])

    def test_progress_follows_a_moving_car(self):
        self.rig.calibrate()
        values = []
        for k in range(10):
            self.rig.pos("44", 1000 + 250 * k, raw(1.0 + 0.01 * k))
            values.append(self.rig.rows("44")[-1]["dp"])
        self.assertEqual(values, sorted(values))


class Outage(unittest.TestCase):
    def test_outage_then_resumed(self):
        rig = Rig()
        self.addCleanup(rig.close)
        rig.calibrate()
        rig.pos("44", 1000, raw(1.0))
        rig.bus.emit("trackStatus", {"status": "green"}, at(10000))
        self.assertEqual([s["state"] for s in rig.statuses("44")], ["OUTAGE"])
        rig.pos("44", 12000, raw(1.1))
        self.assertEqual([s["state"] for s in rig.statuses("44")], ["OUTAGE", "RESUMED"])


class LateFixes(unittest.TestCase):
    def setUp(self):
        self.rig = Rig()
        self.addCleanup(self.rig.close)
        self.rig.calibrate()
        self.rig.pos("44", 2000, raw(1.0))

    def test_an_older_fix_is_not_projected_and_keeps_last_good(self):
        self.rig.pos("44", 1000, raw(1.5))
        row = self.rig.rows("44")[-1]
        self.assertTrue(row["valid"])
        self.assertIsNone(row["dp"])
        self.assertEqual(row["lastGoodMs"], 2000)

    def test_a_fix_with_the_same_timestamp_is_not_projected(self):
        self.rig.pos("44", 2000, raw(1.5))
        self.assertIsNone(self.rig.rows("44")[-1]["dp"])

    def test_a_late_fix_does_not_start_an_outage(self):
        self.rig.pos("44", 1000, raw(1.5))
        self.assertEqual(self.rig.statuses("44"), [])

    def test_the_next_fix_projects_from_the_last_good_one(self):
        self.rig.pos("44", 1000, raw(3.0))
        self.rig.pos("44", 2250, raw(1.02))
        self.assertAlmostEqual(self.rig.rows("44")[-1]["dp"], 100.0 * 1.02 / (2 * math.pi), delta=0.15)


class NoCentreline(unittest.TestCase):
    def test_missing_centreline_emits_nothing(self):
        rig = Rig(points=None)
        rig.patch.stop()
        rig.patch = mock.patch(MODULE + ".load_centreline_points_m", return_value=None)
        rig.patch.start()
        self.addCleanup(rig.close)
        rig.calibrate()
        rig.pos("44", 1000, raw(1.0))
        self.assertEqual(rig.rows("44"), [])


class Hygiene(unittest.TestCase):
    def test_the_app_module_does_not_use_the_compiled_projection_or_samples(self):
        text = Path(MODULE.replace(".", "/") + ".py").read_text().lower()
        for word in ("normal_projection", "projection_kernel", "speed_integration", "cardata", "correct"):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
