import json
import os
import subprocess
import sys
import tempfile
import unittest

from tests._batch_support import BATCH_DIR
import compare

EXPECTED = {"outcome": "ok", "sessions": 5, "events": ["a", "b"], "keep": 1}


class CompareTests(unittest.TestCase):
    def test_match_gives_no_diffs(self):
        self.assertEqual(compare.compare(EXPECTED, dict(EXPECTED)), [])

    def test_extra_missing_changed_reports_exactly_three(self):
        actual = {"outcome": "ok", "sessions": 6, "events": ["a", "b"], "extra": True}
        diffs = compare.compare(EXPECTED, actual)
        self.assertEqual(sorted(diffs, key=lambda d: d[0]), [
            ("extra", compare.ABSENT, True),
            ("keep", 1, compare.ABSENT),
            ("sessions", 5, 6),
        ])

    def test_list_length_and_type_differences(self):
        diffs = compare.compare({"l": [1, 2], "n": 1}, {"l": [1], "n": True})
        paths = sorted(d[0] for d in diffs)
        self.assertEqual(paths, ["l[1]", "n"])

    def test_drop_normaliser_ignores_volatile_keys(self):
        spec = {"drop": ["events.*.ts", "stamp"]}
        exp = {"events": [{"n": "a", "ts": 1}], "stamp": "x"}
        act = {"events": [{"n": "a", "ts": 99}]}
        self.assertEqual(compare.compare(exp, act, spec), [])

    def test_regex_normaliser_masks_port_and_paths(self):
        spec = {"regex": [{"pattern": r"127\.0\.0\.1:\d+", "replace": "127.0.0.1:<PORT>"},
                          {"pattern": r"/tmp/[^ ]+", "replace": "<TMP>"}]}
        exp = {"m": "curl failed at http://127.0.0.1:<PORT>/x in <TMP>"}
        act = {"m": "curl failed at http://127.0.0.1:41233/x in /tmp/abc/def"}
        self.assertEqual(compare.compare(exp, act, spec), [])

    def test_sort_normaliser_ignores_order(self):
        spec = {"sort": ["events"]}
        self.assertEqual(compare.compare({"events": ["b", "a"]}, {"events": ["a", "b"]}, spec), [])
        self.assertNotEqual(compare.compare({"events": ["b", "a"]}, {"events": ["a", "b"]}), [])

    def test_normalise_does_not_mutate_input(self):
        data = {"stamp": 1, "k": 2}
        compare.normalise(data, {"drop": ["stamp"]})
        self.assertIn("stamp", data)


class CompareCliTests(unittest.TestCase):
    def _run(self, expected, actual):
        tmp = tempfile.mkdtemp(prefix="b972-")
        e, a = os.path.join(tmp, "e.json"), os.path.join(tmp, "a.json")
        for path, obj in ((e, expected), (a, actual)):
            with open(path, "w") as f:
                json.dump(obj, f)
        return subprocess.run([sys.executable, os.path.join(BATCH_DIR, "compare.py"), e, a],
                              capture_output=True, text=True)

    def test_cli_exit_zero_on_match(self):
        r = self._run(EXPECTED, EXPECTED)
        self.assertEqual(r.returncode, 0)
        self.assertIn("MATCH", r.stdout)

    def test_cli_exit_one_and_prints_each_difference(self):
        r = self._run(EXPECTED, {"outcome": "ok", "sessions": 6, "events": ["a", "b"], "extra": 1})
        self.assertEqual(r.returncode, 1)
        self.assertIn("sessions: expected 5, actual 6", r.stdout)
        self.assertIn("extra: expected \"<absent>\", actual 1", r.stdout)
        self.assertIn("keep: expected 1", r.stdout)
        self.assertIn("3 difference(s)", r.stdout)


if __name__ == "__main__":
    unittest.main()
