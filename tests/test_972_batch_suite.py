import os
import tempfile
import unittest

from tests import _batch_support
import suite

JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest" tests="5">
<testcase classname="tests.test_a" name="test_ok"/>
<testcase classname="tests.test_a" name="test_bad"><failure message="boom">tb</failure></testcase>
<testcase classname="tests.test_a" name="test_err"><error message="setup">tb</error></testcase>
<testcase classname="tests.test_b.TestC" name="test_skip"><skipped message="why"/></testcase>
<testcase classname="tests.test_b.TestC" name="test_ok"/>
</testsuite></testsuites>
"""

TAP_FLAT = """TAP version 13
# Subtest: alpha works
ok 1 - alpha works
  ---
  duration_ms: 1.5
  ...
# Subtest: beta breaks
not ok 2 - beta breaks
  ---
  error: 'x'
  ...
# Subtest: gamma later
ok 3 - gamma later # SKIP not now
1..3
# tests 3
# pass 1
# fail 1
# skipped 1
"""

TAP_NESTED = """TAP version 13
# Subtest: /work/wt/tests/a.mjs
    # Subtest: inner one
    ok 1 - inner one
      ---
      ...
    # Subtest: inner two
    not ok 2 - inner two
      ---
      ...
    1..2
not ok 1 - /work/wt/tests/a.mjs
  ---
  ...
# Subtest: /work/wt/tests/b.mjs
    # Subtest: inner one
    ok 1 - inner one
    1..1
ok 2 - /work/wt/tests/b.mjs
1..2
"""


class ParserTests(unittest.TestCase):
    def test_junit_outcomes(self):
        r = suite.parse_junit(JUNIT)
        self.assertEqual(r["tests.test_a::test_ok"], suite.PASSED)
        self.assertEqual(r["tests.test_a::test_bad"], suite.FAILED)
        self.assertEqual(r["tests.test_a::test_err"], suite.FAILED)
        self.assertEqual(r["tests.test_b.TestC::test_skip"], suite.SKIPPED)
        self.assertEqual(suite.summarise(r), {"total": 5, "passed": 2, "failed": 2, "skipped": 1})

    def test_junit_duplicate_ids_kept_apart(self):
        xml = '<testsuite><testcase classname="c" name="n"/><testcase classname="c" name="n"><failure/></testcase></testsuite>'
        r = suite.parse_junit(xml)
        self.assertEqual(len(r), 2)
        self.assertEqual(len(suite.failing(r)), 1)

    def test_tap_flat(self):
        r = suite.parse_tap(TAP_FLAT)
        self.assertEqual(r["alpha works"], suite.PASSED)
        self.assertEqual(r["beta breaks"], suite.FAILED)
        self.assertEqual(r["gamma later"], suite.SKIPPED)
        self.assertEqual(suite.tap_counts(TAP_FLAT), {"tests": 3, "pass": 1, "fail": 1, "skipped": 1})

    def test_tap_nested_with_root_stripped(self):
        r = suite.parse_tap(TAP_NESTED, root="/work/wt")
        self.assertEqual(r["tests/a.mjs > inner two"], suite.FAILED)
        self.assertEqual(r["tests/a.mjs > inner one"], suite.PASSED)
        self.assertEqual(r["tests/a.mjs"], suite.FAILED)
        self.assertEqual(r["tests/b.mjs > inner one"], suite.PASSED)
        self.assertEqual(r["tests/b.mjs"], suite.PASSED)

    def test_tap_same_content_under_different_roots_is_equal(self):
        a = suite.parse_tap(TAP_NESTED, root="/work/wt")
        b = suite.parse_tap(TAP_NESTED.replace("/work/wt", "/work/base"), root="/work/base")
        self.assertEqual(a, b)


class DiffTests(unittest.TestCase):
    def test_new_fixed_both_gone(self):
        base = {"t_both": "failed", "t_fixed": "failed", "t_gone": "failed",
                "t_skip": "failed", "t_ok": "passed"}
        head = {"t_both": "failed", "t_fixed": "passed", "t_new": "failed",
                "t_skip": "skipped", "t_ok": "failed"}
        d = suite.diff_failing(base, head)
        self.assertEqual(d["new"], ["t_new", "t_ok"])
        self.assertEqual(d["fixed"], ["t_fixed"])
        self.assertEqual(d["gone"], ["t_gone"])
        self.assertEqual(d["skipped_now"], ["t_skip"])
        self.assertEqual(d["both"], ["t_both"])
        self.assertEqual((d["baseline_failing"], d["head_failing"]), (4, 3))

    def test_deleted_test_is_gone_not_fixed(self):
        d = suite.diff_failing({"old": "failed"}, {"other": "passed"})
        self.assertEqual(d["gone"], ["old"])
        self.assertEqual(d["fixed"], [])
        self.assertEqual(d["new"], [])

    def test_identical_failing_sets_have_no_new(self):
        r = {"a": "failed", "b": "passed"}
        self.assertEqual(suite.diff_failing(r, dict(r))["new"], [])


class ListTests(unittest.TestCase):
    def test_roundtrip_and_drift(self):
        path = os.path.join(tempfile.mkdtemp(prefix="b972-"), "k.txt")
        suite.write_list(path, {"b", "a"})
        with open(path) as f:
            self.assertEqual(f.read(), "a\nb\n")
        stored = suite.read_list(path)
        self.assertEqual(stored, {"a", "b"})
        d = suite.drift({"a": "failed", "c": "failed", "b": "passed"}, stored)
        self.assertEqual(d, {"added": ["c"], "removed": ["b"]})

    def test_missing_list_is_empty(self):
        self.assertEqual(suite.read_list("/nonexistent/x.txt"), set())

    def test_stored_list_as_baseline_for_fast_mode(self):
        base = suite.results_from_list({"x"})
        d = suite.diff_failing(base, {"x": "failed", "y": "failed"})
        self.assertEqual((d["new"], d["both"]), (["y"], ["x"]))


if __name__ == "__main__":
    unittest.main()
