import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.processing.message_bus import SessionMessageBus
from app.processing.processors.telemetry_lap_processor import (
    FIX_CAP,
    FIX_KEEP,
    TelemetryLapProcessor,
)
from app.processing.speed_integration import SpeedSample, integrate

T0 = datetime(2026, 7, 3, 12, 0, 0, tzinfo=timezone.utc)
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "pit_entry_1090.json"
LENGTH_M = 5891.0


def at(ms):
    return T0 + timedelta(milliseconds=ms)


def make(length_m):
    bus = SessionMessageBus()
    bus.session_start = T0
    proc = TelemetryLapProcessor(bus, "practice", Path("/nonexistent/Practice1"))
    proc._table_loaded = True
    proc._length_m = length_m
    proc.subscribe()
    laps = {}

    def cap(topic, payload, clock_time):
        if topic.startswith("telemetryLap:"):
            laps[topic] = payload
    bus.tap(cap)
    return bus, laps


def run_pit_entry():
    data = json.loads(FIXTURE.read_text())
    bus, laps = make(LENGTH_M)
    first = data["rows"][0][0]
    bus.emit("driverStatus:1", "TRACK", at(first))
    bus.emit("trackStatus", {"status": "green"}, at(first))
    pitted = False
    for row in data["rows"]:
        off, kind = row[0], row[1]
        if not pitted and off >= data["pitMs"]:
            pitted = True
            bus.emit("driverStatus:1", "PIT", at(data["pitMs"]))
        if kind == "p":
            x, y, dp, mdp = row[2:]
            bus.emit("livePosition:1", {"offsetMs": off, "x": x, "y": y, "dp": dp, "mdp": mdp,
                                        "valid": x is not None}, at(off))
        else:
            speed, rpm, gear, throttle, brake = row[2:]
            bus.emit("liveTelemetry:1", {"valid": True, "offsetMs": off, "speed": speed, "rpm": rpm, "gear": gear,
                                         "throttle": throttle, "brake": brake}, at(off))
    for extra in range(1, 90):
        bus.emit("trackStatus", {"status": "green"}, at(data["pitMs"] + extra * 1000))
    return data, laps["telemetryLap:1:1"]


class PitEntrySamples(unittest.TestCase):
    def setUp(self):
        self.data, self.lap = run_pit_entry()

    def test_every_sample_keeps_a_row(self):
        rows = self.data["rows"]
        first_fix = next(r[0] for r in rows if r[1] == "p" and r[4] is not None)
        expected = [r[0] for r in rows if r[1] == "t" and first_fix <= r[0] < self.data["pitMs"]]
        self.assertEqual([r[0] for r in self.lap], expected)

    def test_off_band_samples_are_placed_by_speed_from_the_last_in_band_fix(self):
        rows = self.data["rows"]
        tel = [SpeedSample(r[0] / 1000.0, *r[2:]) for r in rows if r[1] == "t"]
        in_band = [r for r in rows if r[1] == "p" and r[4] is not None]
        off_band = [r[0] for r in rows if r[1] == "p" and r[4] is None and r[5] is not None]
        checked, previous = [], None
        for row in self.lap:
            held, previous = row[3] == previous, row[3]
            anchor = max((r for r in in_band if r[0] <= row[0]), key=lambda r: r[0], default=None)
            if anchor is None or held:
                continue
            until = min((r[0] for r in in_band if r[0] > row[0]), default=float("inf"))
            if not any(anchor[0] < t < until for t in off_band):
                continue
            travelled = integrate(tel, anchor[0] / 1000.0, row[0] / 1000.0).distance_m
            self.assertAlmostEqual(row[3], anchor[4] + travelled / LENGTH_M * 100.0, delta=0.1, msg=row[0])
            self.assertEqual(row[9], anchor[0])
            checked.append(row[0])
        self.assertGreater(len(checked), 10)
        self.assertGreater(max(checked), 1250000)

    def test_along_lap_distance_never_goes_backwards(self):
        dps = [r[3] for r in self.lap]
        self.assertEqual(dps, sorted(dps))


LEN = 1000.0
FAST = 72
SLOW = 36
FAR = "far"


def run(seconds, fix, speed=lambda t: SLOW, silent=lambda t: False, hints=False):
    bus, laps = make(LEN)
    bus.emit("driverStatus:1", "TRACK", at(0))
    bus.emit("trackStatus", {"status": "green"}, at(0))
    if hints:
        bus.emit("driverSegments:1", {"counts": {0: 5, 1: 5, 2: 5}, "updates": [(0, 0, True)]}, at(0))
    for k in range(int(seconds * 4)):
        ms = 1000 + k * 250
        t = k / 4
        got = fix(t)
        if got is not None:
            dp, mdp = got
            row = {"offsetMs": ms, "x": 1, "y": 1, "dp": dp, "mdp": mdp, "valid": True}
            if mdp == FAR:
                row.update(mdp=None, far=True)
            bus.emit("livePosition:1", row, at(ms))
        if silent(t):
            continue
        bus.emit("liveTelemetry:1", {"valid": True, "offsetMs": ms + 10, "speed": speed(t), "rpm": 9000 + k,
                                     "gear": 3, "throttle": 50, "brake": 0}, at(ms + 10))
    end = 1000 + int(seconds * 1000)
    bus.emit("driverStatus:1", "PIT", at(end))
    for extra in range(1, 90):
        bus.emit("trackStatus", {"status": "green"}, at(end + extra * 1000))
    rows = laps.get("telemetryLap:1:1", [])
    return {(r[0] - 1010) / 1000: r[3] for r in rows}


def band(lo, hi, off_mdp=90.0, back=lambda t: 10 + t):
    def fix(t):
        if lo <= t < hi:
            return None, off_mdp
        return (10 + t if t < lo else back(t)), None
    return fix


def every(seconds):
    return [k / 4 for k in range(int(seconds * 4))]


class OffBandStretches(unittest.TestCase):
    def test_a_short_stretch_uses_speed_and_not_the_next_fix(self):
        rows = run(8, band(3.25, 4.5), speed=lambda t: FAST if t >= 3 else SLOW)
        self.assertEqual(list(rows), every(8))
        self.assertAlmostEqual(rows[4.0], rows[3.0] + 2.0, delta=0.1)

    def test_rows_after_the_return_are_held_until_the_car_is_past_them(self):
        rows = run(14, band(3.0, 6.0), speed=lambda t: FAST if 3 <= t < 6 else SLOW)
        values = list(rows.values())
        self.assertEqual(list(rows), every(14))
        self.assertEqual(values, sorted(values))
        self.assertEqual(rows[7.0], rows[6.0])
        self.assertAlmostEqual(rows[13.0], 23.0, delta=0.05)

    def test_a_stretch_longer_than_twenty_seconds_keeps_every_sample(self):
        rows = run(40, band(3.0, 33.0))
        self.assertEqual(list(rows), every(40))
        self.assertAlmostEqual(rows[32.0], 10 + 32.0, delta=0.2)

    def test_minisector_hints_do_not_drop_off_band_samples(self):
        rows = run(14, band(3.0, 9.0), hints=True)
        self.assertTrue(set(every(9)[12:]) <= set(rows))

    def test_a_telemetry_gap_inside_the_stretch_is_bridged_by_the_speed_either_side(self):
        rows = run(12, band(3.0, 9.0), silent=lambda t: 4 <= t < 6)
        self.assertEqual(list(rows), [t for t in every(12) if not 4 <= t < 6])
        self.assertAlmostEqual(rows[6.0], 16.0, delta=0.1)
        self.assertAlmostEqual(rows[8.0], 18.0, delta=0.1)

    def test_rows_flagged_far_are_inferred_from_speed(self):
        rows = run(8, band(3.25, 4.5, off_mdp=FAR), speed=lambda t: FAST if t >= 3 else SLOW)
        self.assertEqual(list(rows), every(8))
        self.assertAlmostEqual(rows[4.0], rows[3.0] + 2.0, delta=0.1)

    def test_no_in_band_fix_yet_places_nothing_from_mdp(self):
        rows = run(8, lambda t: (None, 50.0) if t < 4 else (10 + t, 10 + t))
        self.assertEqual(min(rows), 4.0)
        self.assertLess(max(rows.values()), 20)

    def test_a_row_with_neither_value_is_not_an_off_band_row(self):
        rows = run(8, lambda t: (None, None) if 3 <= t < 4 else (10 + t, 10 + t),
                   speed=lambda t: FAST if t >= 3 else SLOW)
        self.assertAlmostEqual(rows[3.5], 13.5, delta=0.05)

    def test_a_repeated_off_band_row_changes_nothing(self):
        bus, _ = make(LEN)
        proc = TelemetryLapProcessor(bus, "practice", Path("/nonexistent/Practice1"))
        for ms in (2000, 2000, 1500):
            proc._on_position("1", {"offsetMs": ms, "dp": None, "mdp": 5.0})
        self.assertEqual(proc._cars["1"].off_t, [2.0])

    def test_rows_without_a_time_are_ignored_and_the_buffers_stay_bounded(self):
        bus, _ = make(LEN)
        proc = TelemetryLapProcessor(bus, "practice", Path("/nonexistent/Practice1"))
        proc._table_loaded = True
        proc._on_position("1", {"offsetMs": None, "dp": None, "mdp": 5.0})
        self.assertEqual(proc._cars, {})
        for k in range(1, FIX_CAP + 2):
            proc._on_position("1", {"offsetMs": k * 250, "dp": None, "mdp": 5.0})
        self.assertEqual(len(proc._cars["1"].off_t), FIX_KEEP)
        for k in range(1, FIX_CAP + 3):
            proc._on_position("2", {"offsetMs": k * 250, "dp": 5.0, "mdp": 5.0})
        self.assertEqual(len(proc._cars["2"].fix_t), len(proc._cars["2"].fix_u))
        self.assertLessEqual(len(proc._cars["2"].fix_t), FIX_CAP)

    def test_a_step_back_on_the_track_still_drops_rows(self):
        rows = run(8, lambda t: (10 + t - (1.5 if 4 <= t < 4.5 else 0), None))
        self.assertLess(len(rows), len(every(8)))


if __name__ == "__main__":
    unittest.main()
