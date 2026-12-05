import ast
import re
import unittest
from pathlib import Path

from tests.unit.live_processors_support import ABSENT, CHANNELS, TELEMETRY_KEYS, Rig, TELEMETRY_MODULE

MODULE_FILE = Path(__file__).resolve().parents[2] / "app/processing/processors/live_telemetry_processor.py"
BANNED_IMPORTS = ("centreline", "track_calibration", "normal_projection", "speed_integration",
                  "track_geometry", "delta_model", "svg_generator", "unified_telemetry")


def tel(rig, num="44"):
    return rig.rows("liveTelemetry", num)


class Base(unittest.TestCase):
    def rig(self, **kw):
        r = Rig(position=False, telemetry=True, **kw)
        self.addCleanup(r.close)
        return r


class NullOnInvalid(Base):
    def assert_invalid(self, row, last_good, offset):
        for key in CHANNELS:
            self.assertIsNone(row[key], key)
        self.assertFalse(row["valid"])
        self.assertEqual(row["lastGoodMs"], last_good)
        self.assertEqual(row["freshnessMs"], offset - last_good)

    def test_invalid_throttle_or_brake_nulls_every_channel_and_keeps_last_good(self):
        cases = {
            "throttle_104": dict(thr=104),
            "throttle_101": dict(thr=101),
            "throttle_negative": dict(thr=-1),
            "brake_104": dict(brk=104),
            "brake_101": dict(brk=101),
            "brake_negative": dict(brk=-0.5),
            "both_104": dict(thr=104, brk=104),
        }
        for name, kw in cases.items():
            with self.subTest(name):
                r = self.rig()
                r.car("44", 10000)
                r.car("44", 10250, **kw)
                good, bad = tel(r)
                self.assertTrue(good["valid"])
                self.assert_invalid(bad, 10000, 10250)

    def test_invalid_speed_nulls_every_channel_and_keeps_last_good(self):
        cases = {
            "negative": -1.0,
            "above_432": 433.0,
            "nan": float("nan"),
            "inf": float("inf"),
            "absent": ABSENT,
        }
        for name, speed in cases.items():
            with self.subTest(name):
                r = self.rig()
                r.car("44", 10000)
                r.car("44", 10250, speed=speed)
                self.assert_invalid(tel(r)[1], 10000, 10250)

    def test_empty_channels_entry_is_emitted_as_invalid(self):
        r = self.rig()
        r.car("44", 10000)
        r.car_raw("44", 10500, {})
        self.assert_invalid(tel(r)[1], 10000, 10500)

    def test_boundary_values_are_valid(self):
        for kw in (dict(speed=0.0, thr=0, brk=0), dict(speed=432.0, thr=100, brk=100)):
            with self.subTest(kw):
                r = self.rig()
                r.car("44", 10000, **kw)
                row = tel(r)[0]
                self.assertTrue(row["valid"])
                self.assertEqual(row["lastGoodMs"], 10000)
                self.assertEqual(row["speed"], kw["speed"])
                self.assertEqual(row["throttle"], kw["thr"])
                self.assertEqual(row["brake"], kw["brk"])

    def test_valid_sample_carries_the_channel_values_unchanged(self):
        r = self.rig()
        r.car("44", 10000, speed=287.0, rpm=11200, gear=7, thr=93, brk=0)
        row = tel(r)[0]
        self.assertEqual((row["speed"], row["rpm"], row["gear"], row["throttle"], row["brake"]),
                         (287.0, 11200, 7, 93, 0))
        self.assertTrue(row["valid"])
        self.assertEqual(row["offsetMs"], 10000)

    def test_valid_entry_without_rpm_stays_valid_with_that_channel_null(self):
        r = self.rig()
        r.car("44", 10000)
        r.car("44", 10250, rpm=ABSENT)
        row = tel(r)[1]
        self.assertTrue(row["valid"])
        self.assertIsNone(row["rpm"])
        self.assertEqual(row["speed"], 180.0)
        self.assertEqual(row["lastGoodMs"], 10250)
        self.assertEqual(row["freshnessMs"], 0)

    def test_valid_entry_without_gear_stays_valid_with_that_channel_null(self):
        r = self.rig()
        r.car("44", 10000, gear=ABSENT)
        row = tel(r)[0]
        self.assertTrue(row["valid"])
        self.assertIsNone(row["gear"])

    def test_valid_entry_after_invalid_ones_sets_last_good_to_its_own_time(self):
        r = self.rig()
        r.car("44", 10000)
        r.car("44", 10250, thr=104)
        r.car("44", 10500, thr=104)
        r.car("44", 11000)
        rows = tel(r)
        self.assertEqual([x["lastGoodMs"] for x in rows], [10000, 10000, 10000, 11000])
        self.assertEqual(rows[-1]["freshnessMs"], 0)
        self.assertTrue(rows[-1]["valid"])


class Filter(Base):
    def test_car_numbers_above_99_or_non_numeric_emit_nothing(self):
        r = self.rig()
        for num in ("100", "255", "abc", ""):
            r.car(num, 10000)
        self.assertEqual([t for t in r.topics() if t.startswith("liveTelemetry")], [])

    def test_car_99_is_emitted_and_100_in_the_same_entry_is_not(self):
        r = self.rig()
        ch = {"2": 100.0, "0": 9000, "3": 4, "4": 50, "5": 0}
        r.car_many(10000, {"99": {"Channels": ch}, "100": {"Channels": ch}, "x": {"Channels": ch}})
        self.assertEqual([t for t in r.topics() if t.startswith("liveTelemetry")], ["liveTelemetry:99"])

    def test_non_dict_car_entries_emit_nothing_and_do_not_raise(self):
        r = self.rig()
        r.car_many(10000, {"44": None, "45": "junk", "46": {"Channels": None}})
        self.assertEqual([t for t in r.topics() if t.startswith("liveTelemetry")], [])


class EmissionCount(Base):
    def test_every_input_entry_is_emitted_valid_or_not(self):
        r = self.rig()
        plan = [dict(), dict(thr=104), dict(speed=-5.0), dict(), dict(brk=200), dict(speed=ABSENT),
                dict(), dict(rpm=ABSENT)]
        for k, kw in enumerate(plan):
            r.car("44", 10000 + 250 * k, **kw)
            r.car("7", 10000 + 250 * k)
        self.assertEqual(len(tel(r, "44")), len(plan))
        self.assertEqual(len(tel(r, "7")), len(plan))

    def test_two_cars_in_one_message_each_get_a_row(self):
        r = self.rig()
        ch = {"2": 100.0, "0": 9000, "3": 4, "4": 50, "5": 0}
        r.car_many(10000, {"1": {"Channels": dict(ch)}, "2": {"Channels": dict(ch, **{"4": 104})}})
        self.assertTrue(tel(r, "1")[0]["valid"])
        self.assertFalse(tel(r, "2")[0]["valid"])

    def test_cars_do_not_share_last_good_state(self):
        r = self.rig()
        r.car("1", 10000)
        r.car("2", 10100, thr=104)
        self.assertEqual(tel(r, "1")[0]["lastGoodMs"], 10000)
        self.assertIsNone(tel(r, "2")[0]["lastGoodMs"])


class Freshness(Base):
    def test_valid_sample_has_zero_integer_freshness(self):
        r = self.rig()
        r.car("44", 10000)
        row = tel(r)[0]
        self.assertEqual(row["freshnessMs"], 0)
        self.assertIs(type(row["freshnessMs"]), int)
        self.assertIs(type(row["lastGoodMs"]), int)
        self.assertIs(type(row["offsetMs"]), int)

    def test_invalid_samples_age_the_last_good_sample(self):
        r = self.rig()
        r.car("44", 10000)
        r.car("44", 10750, thr=104)
        r.car("44", 12000, thr=104)
        rows = tel(r)
        self.assertEqual([x["freshnessMs"] for x in rows], [0, 750, 2000])
        self.assertTrue(all(type(x["freshnessMs"]) is int for x in rows))

    def test_before_any_valid_sample_last_good_and_freshness_are_null(self):
        r = self.rig()
        r.car("44", 10000, thr=104)
        r.car("44", 10250, speed=ABSENT)
        for row in tel(r):
            self.assertIsNone(row["lastGoodMs"])
            self.assertIsNone(row["freshnessMs"])
            self.assertFalse(row["valid"])

    def test_freshness_depends_on_entry_offsets_only_not_wall_clock(self):
        import time
        from unittest import mock

        def run(step):
            ticks = iter(range(0, 10 ** 7, step))
            with mock.patch.object(time, "time", lambda: next(ticks)), \
                    mock.patch.object(time, "monotonic", lambda: next(ticks)), \
                    mock.patch.object(time, "perf_counter", lambda: next(ticks)):
                r = self.rig()
                r.car("44", 10000)
                r.car("44", 10400, thr=104)
                r.car("44", 11300)
                r.car("44", 11500, speed=-2.0)
            return tel(r)

        self.assertEqual(run(1), run(100000))

    def test_offset_is_bus_time_since_the_first_message(self):
        r = self.rig()
        r.car("44", 12345)
        self.assertEqual(tel(r)[0]["offsetMs"], 12345)


class PayloadShape(Base):
    def test_payload_keys_are_exactly_the_specified_set(self):
        r = self.rig()
        r.car("44", 10000)
        r.car("44", 10250, thr=104)
        for row in tel(r):
            self.assertEqual(set(row), TELEMETRY_KEYS)

    def test_no_position_or_lap_keys_in_any_row(self):
        r = self.rig()
        r.car("44", 10000)
        for banned in ("x", "y", "z", "dp", "station", "lap", "lapElapsedMs", "mode"):
            self.assertNotIn(banned, tel(r)[0])


class IndependenceFromPosition(Base):
    def cars(self, r):
        for k in range(8):
            r.car("44", 10000 + 250 * k, speed=150.0 + k, thr=(104 if k == 4 else 40))

    def test_output_is_identical_with_and_without_position_messages(self):
        plain = self.rig()
        self.cars(plain)
        mixed = self.rig()
        for k in range(8):
            mixed.pos_raw("44", 1000.0 + k, 2000.0 + k, 10000 + 250 * k)
            mixed.pos_raw("44", 0, 0, 10100 + 250 * k)
            mixed.car("44", 10000 + 250 * k, speed=150.0 + k, thr=(104 if k == 4 else 40))
        self.assertEqual(tel(plain), tel(mixed))

    def test_output_is_identical_whether_position_arrives_before_or_after(self):
        before = self.rig()
        after = self.rig()
        for k in range(8):
            before.pos_raw("44", 1000.0 + k, 2000.0, 10000 + 250 * k - 10)
            before.car("44", 10000 + 250 * k, speed=150.0 + k)
        for k in range(8):
            after.car("44", 10000 + 250 * k, speed=150.0 + k)
            after.pos_raw("44", 1000.0 + k, 2000.0, 10000 + 250 * k + 10)
        self.assertEqual(tel(before), tel(after))

    def test_position_messages_alone_emit_no_telemetry_row(self):
        r = self.rig()
        r.pos_raw("44", 1000.0, 2000.0, 10000)
        self.assertEqual(tel(r), [])


class NoCalibrationDependency(Base):
    def test_emits_from_the_first_car_data_without_any_calibration(self):
        r = self.rig(calibrate=False)
        r.car("44", 10000)
        rows = tel(r)
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["valid"])

    def test_emits_on_a_bus_that_has_seen_no_other_message(self):
        from app.processing.message_bus import SessionMessageBus
        from app.processing.processors.live_telemetry_processor import LiveTelemetryProcessor
        from tests.unit.live_processors_support import at
        bus = SessionMessageBus()
        seen = []
        bus.tap(lambda topic, data, ct: seen.append(topic))
        LiveTelemetryProcessor(bus, "practice").subscribe()
        bus.emit("CarData.z", {"Entries": [{"Cars": {"5": {"Channels": {"2": 100.0, "4": 50, "5": 0}}}}]},
                 at(20000))
        self.assertEqual([t for t in seen if t.startswith("liveTelemetry:")], ["liveTelemetry:5"])


class ModuleHygiene(unittest.TestCase):
    def source(self):
        return MODULE_FILE.read_text()

    def test_module_file_exists_at_the_chosen_path(self):
        self.assertTrue(MODULE_FILE.is_file())
        self.assertEqual(TELEMETRY_MODULE, "app.processing.processors.live_telemetry_processor")

    def test_imports_no_centreline_calibration_projector_or_geometry_module(self):
        tree = ast.parse(self.source())
        names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.append(node.module or "")
                names.extend(f"{node.module}.{a.name}" for a in node.names)
        for name in names:
            for banned in BANNED_IMPORTS:
                self.assertNotIn(banned, name, name)

    def test_has_no_live_versus_replay_branch(self):
        self.assertIsNone(re.search(r"\b(is_live|replay|live_mode|tail_follow)\b", self.source()))

    def test_reads_no_wall_clock(self):
        src = self.source()
        for banned in ("time.time(", "monotonic", "perf_counter", "datetime.now", "utcnow", "time.sleep"):
            self.assertNotIn(banned, src)

    def test_has_no_comments_and_no_em_dash(self):
        import io
        import tokenize
        src = self.source()
        comments = [t for t in tokenize.generate_tokens(io.StringIO(src).readline) if t.type == tokenize.COMMENT]
        self.assertEqual(comments, [])
        self.assertNotIn("\u2014", src)

    def test_class_is_named_as_planned(self):
        from app.processing.processors.live_telemetry_processor import LiveTelemetryProcessor
        self.assertTrue(callable(LiveTelemetryProcessor))


if __name__ == "__main__":
    unittest.main()
