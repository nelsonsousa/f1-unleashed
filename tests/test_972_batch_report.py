import copy
import json
import os
import unittest

from tests._batch_support import BATCH_DIR
import report
import suite

with open(os.path.join(BATCH_DIR, "gates.json")) as _f:
    GATES = json.load(_f)

OK_INTEGRITY = {"unchanged": True, "modified": [], "missing": [], "extra": []}


def make_run():
    base = {"t_both": "failed", "t_fixed": "failed", "t_gone": "failed", "t_ok": "passed"}
    head = {"t_both": "failed", "t_fixed": "passed", "t_ok": "passed"}
    return {
        "head": {"sha": "a" * 40, "short": "aaaaaaa", "tree": "t" * 40},
        "base": {"sha": "b" * 40, "short": "bbbbbbb", "tree": "u" * 40},
        "generated": "2026-10-16T12:00:00Z", "baseline_mode": "run", "dirty_files": 0,
        "image_build": "test", "req_status": "ok", "cpus": 4, "wall_seconds": 61.0,
        "commands": [{"cmd": "pytest -q", "tail": "1 failed, 2 passed"}],
        "pytest_diff": suite.diff_failing(base, head),
        "node_diff": suite.diff_failing({"n1": "failed"}, {"n1": "failed"}),
        "pytest_line_head": "1 failed, 2 passed", "pytest_line_base": "3 failed, 1 passed",
        "node_line_head": "# tests 1 # fail 1", "node_line_base": "# tests 1 # fail 1",
        "patch": {"files": {"app/a.py": {"hit": 9, "executable": 10, "uncovered": [7], "in_report": True}},
                  "hit": 9, "executable": 10, "percent": 90.0},
        "critical": {"files": {}, "hit": 0, "total": 0, "percent": 100.0, "vacuous": True},
        "project_head": 80.0, "project_base": 80.0, "delta": 0.0,
        "scenarios": [{"name": "live_x", "kind": "live", "mode": "", "diffs": [], "error": None}],
        "integrity": {"commit": dict(OK_INTEGRITY), "baseline": dict(OK_INTEGRITY)},
        "drift": {"pytest": {"added": [], "removed": []}, "node": {"added": ["x"], "removed": []}},
        "raw_dir": "/out/raw", "coverage_baseline": "/out/coverage-baseline.json",
    }


def gate(results, name):
    return next(g for g in results if g["name"] == name)


class VerdictTests(unittest.TestCase):
    def test_all_pass_exit_zero(self):
        r = report.evaluate(make_run(), GATES)
        self.assertEqual(report.exit_code(r), 0)
        self.assertTrue(all(g["ok"] for g in r))

    def test_new_pytest_failure_exits_one_and_is_named(self):
        run = make_run()
        run["pytest_diff"]["new"] = ["t_new"]
        r = report.evaluate(run, GATES)
        self.assertEqual(report.exit_code(r), 1)
        self.assertFalse(gate(r, "no new pytest failures")["ok"])
        self.assertIn("FAIL: no new pytest failures", report.render(run, GATES, r))

    def test_new_node_failure_fails(self):
        run = make_run()
        run["node_diff"]["new"] = ["n2"]
        self.assertFalse(gate(report.evaluate(run, GATES), "no new node failures")["ok"])

    def test_scenario_difference_or_error_fails(self):
        run = make_run()
        run["scenarios"].append({"name": "ics_x", "kind": "ics", "mode": "valid",
                                 "diffs": [("sessions", 5, 6)], "error": None})
        self.assertFalse(gate(report.evaluate(run, GATES), "scenarios match expectation")["ok"])
        run["scenarios"][-1] = {"name": "ics_y", "kind": "ics", "mode": "empty", "diffs": [], "error": "boom"}
        self.assertFalse(gate(report.evaluate(run, GATES), "scenarios match expectation")["ok"])

    def test_tree_modified_fails(self):
        run = make_run()
        run["integrity"]["commit"] = {"unchanged": False, "modified": ["a.py"], "missing": [], "extra": []}
        self.assertFalse(gate(report.evaluate(run, GATES), "tested trees unchanged")["ok"])

    def test_patch_threshold_comes_from_gates_json_boundary(self):
        run = make_run()
        run["patch"]["percent"] = 89.9
        self.assertFalse(gate(report.evaluate(run, GATES), "patch coverage")["ok"])
        self.assertTrue(gate(report.evaluate(make_run(), GATES), "patch coverage")["ok"])
        looser = dict(GATES, patch_min=50.0)
        self.assertTrue(gate(report.evaluate(run, looser), "patch coverage")["ok"])

    def test_project_coverage_decrease_fails(self):
        run = make_run()
        run["delta"] = -0.1
        self.assertFalse(gate(report.evaluate(run, GATES), "project coverage not decreased")["ok"])

    def test_missing_baseline_coverage_is_not_measured_not_failed(self):
        run = make_run()
        run["delta"] = None
        r = report.evaluate(run, GATES)
        self.assertIsNone(gate(r, "project coverage not decreased")["ok"])
        self.assertEqual(report.exit_code(r), 0)
        self.assertIn("Gate not measured: project coverage not decreased", report.render(run, GATES, r))

    def test_critical_branch_must_be_full(self):
        run = make_run()
        run["critical"] = {"files": {"app/processing/x.py": {"hit": 1, "total": 2, "missing": [(3, 4)]}},
                           "hit": 1, "total": 2, "percent": 50.0, "vacuous": False}
        r = report.evaluate(run, GATES)
        self.assertFalse(gate(r, "branch coverage on changed critical-path lines")["ok"])
        self.assertIn("3->4", report.render(run, GATES, r))

    def test_requirements_drift_fails_unless_allowed(self):
        run = make_run()
        run["req_status"] = "drift"
        r = report.evaluate(run, GATES)
        self.assertFalse(gate(r, "requirements match image")["ok"])
        self.assertIn("REQUIREMENTS DRIFT: rebuild the image from aaaaaaa", gate(r, "requirements match image")["value"])
        run["allow_req_drift"] = True
        r = report.evaluate(run, GATES)
        self.assertTrue(gate(r, "requirements match image")["ok"])
        self.assertIn("Requirements drift allowed by flag", report.render(run, GATES, r))


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.run = make_run()
        self.md = report.render(self.run, GATES, report.evaluate(self.run, GATES))

    def test_headings_in_order_match_consolidated_run(self):
        wanted = ["# Verification output: aaaaaaa vs bbbbbbb", "## Commands",
                  "## Failing set comparison (pytest)", "## Failing set comparison (node)",
                  "## Changed-line coverage (app/*.py, added lines vs bbbbbbb)", "## Scenarios",
                  "## Tree integrity", "## Environment drift (informational)", "## Gates",
                  "## Verdict", "## Unverified"]
        pos = [self.md.index(h) for h in wanted]
        self.assertEqual(pos, sorted(pos))

    def test_header_has_full_shas_and_dirty_count_and_wall_time(self):
        self.assertIn("a" * 40, self.md)
        self.assertIn("b" * 40, self.md)
        self.assertIn("dirty files in tested trees: 0", self.md)
        self.assertIn("wall time: 61 s", self.md)

    def test_diff_sections_show_new_fixed_gone_both(self):
        self.assertIn("Gone (deleted or renamed, not fixed) (1):\n- t_gone", self.md)
        self.assertIn("Fixed vs baseline (1):\n- t_fixed", self.md)
        self.assertIn("Failing on both (1):\n- t_both", self.md)
        self.assertIn("NEW failures: none", self.md)

    def test_coverage_lines(self):
        self.assertIn("- app/a.py: 9/10 uncovered: 7", self.md)
        self.assertIn("patch coverage: 9/10 = 90.0%", self.md)
        self.assertIn("(vacuous, none changed)", self.md)

    def test_unverified_never_empty_and_lists_static_items(self):
        tail = self.md.split("## Unverified")[1]
        for item in report.STATIC_UNVERIFIED:
            self.assertIn(item, tail)

    def test_drift_and_raw_dir_present(self):
        self.assertIn("- node: 1 failing now but not in the stored list", self.md)
        self.assertIn("Raw outputs: /out/raw", self.md)

    def test_scenario_failure_shows_expected_vs_actual(self):
        run = copy.deepcopy(self.run)
        run["scenarios"][0]["diffs"] = [("sessions", 5, 6)]
        md = report.render(run, GATES, report.evaluate(run, GATES))
        self.assertIn("sessions: expected 5, actual 6", md)
        self.assertIn("| live_x | live |  | FAIL |", md)


if __name__ == "__main__":
    unittest.main()
