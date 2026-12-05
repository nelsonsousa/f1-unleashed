import json
import os
import subprocess
import sys
import tempfile
import unittest

from tests._batch_support import BATCH_DIR
import compare
from feeds import live_transform as lt

FIXTURES = os.path.join(BATCH_DIR, "fixtures")
SCENARIO = os.path.join(BATCH_DIR, "scenarios", "live_drop_heartbeat_truncated", "scenario.json")

SAMPLE = (b'{"Type": "A", "DateTime": "2026-01-01T00:00:01Z", "Json": {}}\n'
          b'{"Type": "Heartbeat", "DateTime": "2026-01-01T00:00:02Z", "Json": {}}\n'
          b'{"Type": "Position.z", "DateTime": "2026-01-01T00:00:03Z", "Json": "x"}\n'
          b'garbage\n'
          b'{"Type": "B", "DateTime": "2026-01-01T00:00:04Z", "Json": {}}\n')


class TransformTests(unittest.TestCase):
    def test_truncate_keeps_first_n(self):
        out = lt.apply_transforms(SAMPLE, [{"op": "truncate", "lines": 2}])
        self.assertEqual(out.count(b"\n"), 2)
        self.assertTrue(out.startswith(SAMPLE.split(b"\n")[0]))

    def test_truncate_past_eof_is_noop(self):
        self.assertEqual(lt.apply_transforms(SAMPLE, [{"op": "truncate", "lines": 99}]), SAMPLE)

    def test_drop_topic_exact_and_keeps_undecodable(self):
        out = lt.apply_transforms(SAMPLE, [{"op": "drop_topic", "topic": "Heartbeat"}])
        self.assertNotIn(b"Heartbeat", out)
        self.assertIn(b"garbage", out)
        self.assertIn(b"Position.z", out)

    def test_drop_topic_match_z_variant(self):
        out = lt.apply_transforms(SAMPLE, [{"op": "drop_topic", "topic": "Position", "match_z": True}])
        self.assertNotIn(b"Position.z", out)
        plain = lt.apply_transforms(SAMPLE, [{"op": "drop_topic", "topic": "Position"}])
        self.assertIn(b"Position.z", plain)

    def test_append_malformed_kinds(self):
        for kind in ("truncated_json", "not_json", "nul_byte"):
            out = lt.apply_transforms(SAMPLE, [{"op": "append_malformed", "kind": kind}])
            self.assertEqual(out.split(b"\n")[-2], lt.MALFORMED[kind])
            self.assertTrue(out.endswith(b"\n"))

    def test_append_malformed_without_trailing_newline(self):
        out = lt.apply_transforms(SAMPLE, [{"op": "append_malformed", "kind": "not_json",
                                             "trailing_newline": False}])
        self.assertTrue(out.endswith(b"not json at all"))

    def test_corrupt_line_damages_only_that_line(self):
        out = lt.apply_transforms(SAMPLE, [{"op": "corrupt_line", "index": 0}]).split(b"\n")
        orig = SAMPLE.split(b"\n")
        self.assertLess(len(out[0]), len(orig[0]))
        self.assertEqual(out[1:], orig[1:])

    def test_corrupt_line_out_of_range_raises(self):
        with self.assertRaises(ValueError):
            lt.apply_transforms(SAMPLE, [{"op": "corrupt_line", "index": 50}])

    def test_unknown_op_and_kind_raise(self):
        with self.assertRaises(ValueError):
            lt.apply_transforms(SAMPLE, [{"op": "nope"}])
        with self.assertRaises(ValueError):
            lt.apply_transforms(SAMPLE, [{"op": "append_malformed", "kind": "nope"}])

    def test_transforms_apply_in_listed_order_and_deterministically(self):
        a = [{"op": "truncate", "lines": 2}, {"op": "drop_topic", "topic": "A"}]
        b = [{"op": "drop_topic", "topic": "A"}, {"op": "truncate", "lines": 2}]
        self.assertNotEqual(lt.apply_transforms(SAMPLE, a), lt.apply_transforms(SAMPLE, b))
        self.assertEqual(lt.apply_transforms(SAMPLE, a), lt.apply_transforms(SAMPLE, a))

    def test_empty_input(self):
        self.assertEqual(lt.apply_transforms(b"", [{"op": "truncate", "lines": 1}]), b"")


def _app_importable():
    try:
        import icalendar
        return True
    except ImportError:
        return False


@unittest.skipUnless(_app_importable(), "app dependencies not installed in this interpreter")
class DriverTests(unittest.TestCase):
    def _run(self, scenario):
        tmp = tempfile.mkdtemp(prefix="b972-")
        path = os.path.join(tmp, "scenario.json")
        with open(path, "w") as f:
            json.dump(scenario, f)
        tree = BATCH_DIR.rsplit(os.sep + "docker", 1)[0]
        r = subprocess.run([sys.executable, os.path.join(BATCH_DIR, "feeds", "scenario_live.py"),
                            "--tree", tree, "--scenario", path, "--fixtures", FIXTURES,
                            "--data-home", os.path.join(tmp, "home")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_checked_in_scenario_matches_its_expectation(self):
        with open(SCENARIO) as f:
            scenario = json.load(f)
        actual = self._run(scenario)
        diffs = compare.compare(scenario["expect"], actual, scenario.get("normalisers"))
        self.assertEqual(diffs, [], compare.format_diffs(diffs))

    def test_dropping_a_topic_changes_the_counts(self):
        with open(SCENARIO) as f:
            scenario = json.load(f)
        scenario["transforms"] = [{"op": "drop_topic", "topic": "WeatherData"}]
        actual = self._run(scenario)
        self.assertNotIn("WeatherData", actual["topic_counts"])
        self.assertIn("Heartbeat", actual["topic_counts"])


if __name__ == "__main__":
    unittest.main()
