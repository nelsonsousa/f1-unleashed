import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

from tests._batch_support import BATCH_DIR, git, make_repo
import run_batch

REQ = {"requirements.txt": "flask==1\n", "requirements-dev.txt": "pytest==1\n"}

JUNIT_FMT = '<testsuite>%s</testsuite>'


def junit(failing, passing):
    cases = "".join('<testcase classname="t" name="%s"><failure/></testcase>' % n for n in failing)
    cases += "".join('<testcase classname="t" name="%s"/>' % n for n in passing)
    return JUNIT_FMT % cases


def tap(failing, passing):
    lines = ["TAP version 13"]
    for i, n in enumerate(failing + passing, 1):
        lines.append("%s %d - %s" % ("not ok" if n in failing else "ok", i, n))
    lines += ["# tests %d" % (len(failing) + len(passing)), "# pass %d" % len(passing),
              "# fail %d" % len(failing)]
    return "\n".join(lines) + "\n"


def coverage_json(executed, missing, executed_br=(), missing_br=(), pct=80.0):
    return {"totals": {"percent_covered": pct},
            "files": {"app/m.py": {"executed_lines": list(executed), "missing_lines": list(missing),
                                   "executed_branches": [list(b) for b in executed_br],
                                   "missing_branches": [list(b) for b in missing_br],
                                   "summary": {"percent_covered": pct}}}}


class FakeExecutor:
    def __init__(self, barrier_size=0, per_label=None, driver_result=None, tamper=None):
        self.jobs = []
        self.drivers = []
        self.barrier = threading.Barrier(barrier_size, timeout=10) if barrier_size else None
        self.per_label = per_label or {}
        self.driver_result = driver_result
        self.tamper = tamper

    def _spec(self, label):
        spec = {"py_fail": [], "py_pass": ["a"], "node_fail": [], "node_pass": ["n"],
                "cov": coverage_json([2, 3], [], [], [], 80.0), "write_xml": True}
        spec.update(self.per_label.get(label, {}))
        return spec

    def run_job(self, job):
        self.jobs.append(job["name"])
        if self.barrier:
            self.barrier.wait()
        spec = self._spec(job["label"])
        d = os.path.dirname(job["out"])
        if job["kind"] == "pytest":
            if spec["write_xml"]:
                with open(os.path.join(d, "pytest.xml"), "w") as f:
                    f.write(junit(spec["py_fail"], spec["py_pass"]))
            with open(job["out"], "w") as f:
                f.write("%d failed, %d passed in 1.00s\n" % (len(spec["py_fail"]), len(spec["py_pass"])))
            with open(os.path.join(d, "coverage.json"), "w") as f:
                json.dump(spec["cov"], f)
            if self.tamper and job["label"] == "commit":
                with open(os.path.join(job["tree"], "app", "m.py"), "a") as f:
                    f.write("# tampered\n")
        else:
            with open(job["out"], "w") as f:
                f.write(tap(spec["node_fail"], spec["node_pass"]))
        return 0

    def run_driver(self, argv, env):
        self.drivers.append(argv)
        if self.driver_result is None:
            raise AssertionError("no driver expected")
        return 0, json.dumps(self.driver_result) + "\n", ""


class RunBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="b972-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src = os.path.join(self.tmp, "src")
        files = dict(REQ)
        files["app/m.py"] = "a = 1\n"
        files["tests/x.mjs"] = "// js\n"
        self.base = make_repo(self.src, files)
        with open(os.path.join(self.src, "app", "m.py"), "w") as f:
            f.write("a = 1\nb = 2\nc = 3\n")
        git(self.src, "commit", "-q", "-am", "head")
        self.head = git(self.src, "rev-parse", "HEAD")
        self.repo = os.path.join(self.src, ".git")
        self.out = os.path.join(self.tmp, "out")
        self.work = os.path.join(self.tmp, "work")
        self.batch = os.path.join(self.tmp, "batch")
        os.makedirs(os.path.join(self.batch, "scenarios", "s1"))
        os.makedirs(os.path.join(self.batch, "expectations"))
        os.makedirs(os.path.join(self.batch, "fixtures"))
        shutil.copy(os.path.join(BATCH_DIR, "gates.json"), self.batch)
        with open(os.path.join(self.batch, "scenarios", "s1", "scenario.json"), "w") as f:
            json.dump({"kind": "live", "expect": {"yielded_lines": 7}}, f)
        self.hashfile = os.path.join(self.tmp, "req.sha256")
        self.write_hashes(REQ)

    def write_hashes(self, files):
        with open(self.hashfile, "w") as f:
            for name, content in files.items():
                f.write("%s  %s\n" % (hashlib.sha256(content.encode()).hexdigest(), name))

    def go(self, ex, *extra, commit=None, baseline=None):
        argv = ["--commit", commit or self.head, "--baseline", baseline or self.base,
                "--repo", self.repo, "--out", self.out, "--work", self.work,
                "--req-hash-file", self.hashfile, "--cpus", "4"] + list(extra)
        args, gates = run_batch.parse_args(argv, self.batch)
        return run_batch.run(args, gates, self.batch, ex)

    def report(self):
        with open(os.path.join(self.out, "report.md")) as f:
            return f.read()

    def test_happy_path_runs_four_jobs_concurrently_and_writes_everything(self):
        ex = FakeExecutor(barrier_size=4, driver_result={"yielded_lines": 7})
        code = self.go(ex)
        self.assertEqual(code, 0, self.report())
        self.assertEqual(sorted(ex.jobs), ["node-baseline", "node-commit", "pytest-baseline", "pytest-commit"])
        md = self.report()
        self.assertIn(self.head, md)
        self.assertIn(self.base, md)
        self.assertIn("PASS: every measured gate passed", md)
        self.assertTrue(os.path.exists(os.path.join(self.out, "coverage-baseline.json")))
        self.assertTrue(os.path.exists(os.path.join(self.out, "raw", "commit", "pytest.xml")))
        self.assertIn("| s1 | live |  | PASS |", md)

    def test_unresolvable_commit_exits_two_before_any_work(self):
        ex = FakeExecutor()
        self.assertEqual(self.go(ex, commit="no-such-ref"), 2)
        self.assertEqual(ex.jobs, [])
        self.assertFalse(os.path.exists(self.work))

    def test_unresolvable_baseline_exits_two(self):
        ex = FakeExecutor()
        self.assertEqual(self.go(ex, baseline="no-such-base"), 2)
        self.assertEqual(ex.jobs, [])

    def test_requirements_drift_exits_two_without_running(self):
        self.write_hashes({"requirements.txt": "flask==2\n", "requirements-dev.txt": REQ["requirements-dev.txt"]})
        ex = FakeExecutor()
        self.assertEqual(self.go(ex), 2)
        self.assertEqual(ex.jobs, [])
        with open(os.path.join(self.out, "error.txt")) as f:
            self.assertIn("REQUIREMENTS DRIFT: rebuild the image from %s" % self.head[:7], f.read())

    def test_requirements_drift_allowed_by_flag_runs_and_is_reported(self):
        self.write_hashes({"requirements.txt": "flask==2\n", "requirements-dev.txt": REQ["requirements-dev.txt"]})
        ex = FakeExecutor(driver_result={"yielded_lines": 7})
        code = self.go(ex, "--allow-req-drift")
        self.assertEqual(code, 0)
        self.assertIn("Requirements drift allowed by flag", self.report())

    def test_new_pytest_failure_exits_one(self):
        ex = FakeExecutor(per_label={"commit": {"py_fail": ["boom"]}}, driver_result={"yielded_lines": 7})
        self.assertEqual(self.go(ex), 1)
        md = self.report()
        self.assertIn("FAIL: no new pytest failures", md)
        self.assertIn("NEW failures (1):\n- t::boom", md)

    def test_failing_on_both_does_not_fail_the_run(self):
        both = {"py_fail": ["old"], "node_fail": ["oldn"]}
        ex = FakeExecutor(per_label={"commit": both, "baseline": both}, driver_result={"yielded_lines": 7})
        self.assertEqual(self.go(ex), 0)
        self.assertIn("Failing on both (1):\n- t::old", self.report())

    def test_new_node_failure_exits_one(self):
        ex = FakeExecutor(per_label={"commit": {"node_fail": ["nbad"]}}, driver_result={"yielded_lines": 7})
        self.assertEqual(self.go(ex), 1)

    def test_scenario_difference_exits_one_with_expected_vs_actual(self):
        ex = FakeExecutor(driver_result={"yielded_lines": 8})
        self.assertEqual(self.go(ex), 1)
        self.assertIn("yielded_lines: expected 7, actual 8", self.report())

    def test_skip_scenarios_runs_no_driver_and_says_so(self):
        ex = FakeExecutor()
        self.assertEqual(self.go(ex, "--skip-scenarios"), 0)
        self.assertEqual(ex.drivers, [])
        self.assertIn("Scenarios skipped", self.report())

    def test_tree_modified_during_run_exits_one(self):
        ex = FakeExecutor(tamper=True, driver_result={"yielded_lines": 7})
        self.assertEqual(self.go(ex), 1)
        self.assertIn("FAIL: tested trees unchanged", self.report())

    def test_low_patch_coverage_exits_one(self):
        cov = coverage_json([2], [3], [], [], 80.0)
        ex = FakeExecutor(per_label={"commit": {"cov": cov}}, driver_result={"yielded_lines": 7})
        self.assertEqual(self.go(ex), 1)
        md = self.report()
        self.assertIn("patch coverage: 1/2 = 50.0%", md)
        self.assertIn("uncovered: 3", md)

    def test_no_baseline_run_uses_stored_lists_and_two_jobs(self):
        with open(os.path.join(self.batch, "expectations", "known_failing_pytest.txt"), "w") as f:
            f.write("t::stored\n")
        ex = FakeExecutor(per_label={"commit": {"py_fail": ["stored"]}}, driver_result={"yielded_lines": 7})
        code = self.go(ex, "--no-baseline-run")
        self.assertEqual(sorted(ex.jobs), ["node-commit", "pytest-commit"])
        self.assertEqual(code, 0, self.report())
        md = self.report()
        self.assertIn("mode: stored list", md)
        self.assertIn("Baseline run skipped", md)
        self.assertIn("Gate not measured: project coverage not decreased", md)

    def test_missing_junit_is_infrastructure_error(self):
        ex = FakeExecutor(per_label={"commit": {"write_xml": False}})
        args, gates = run_batch.parse_args(
            ["--commit", self.head, "--baseline", self.base, "--repo", self.repo, "--out", self.out,
             "--work", self.work, "--req-hash-file", self.hashfile], self.batch)
        with self.assertRaises(run_batch.InfraError):
            run_batch.run(args, gates, self.batch, ex)

    def test_main_maps_infra_error_to_exit_two(self):
        ex = FakeExecutor(per_label={"commit": {"write_xml": False}})
        code = run_batch.main(["--commit", self.head, "--baseline", self.base, "--repo", self.repo,
                               "--out", self.out, "--work", self.work, "--req-hash-file", self.hashfile], ex)
        self.assertEqual(code, 2)

    def test_update_expectations_writes_to_out_not_batch_dir(self):
        both = {"py_fail": ["old"]}
        ex = FakeExecutor(per_label={"baseline": both, "commit": both}, driver_result={"yielded_lines": 7})
        self.go(ex, "--update-expectations")
        with open(os.path.join(self.out, "expectations", "known_failing_pytest.txt")) as f:
            self.assertEqual(f.read(), "t::old\n")
        self.assertEqual(os.listdir(os.path.join(self.batch, "expectations")), [])

    def test_deleted_test_is_reported_gone(self):
        ex = FakeExecutor(per_label={"baseline": {"py_fail": ["deleted"]}}, driver_result={"yielded_lines": 7})
        self.assertEqual(self.go(ex), 0)
        self.assertIn("Gone (deleted or renamed, not fixed) (1):\n- t::deleted", self.report())

    def test_dirty_source_checkout_does_not_reach_tested_tree(self):
        with open(os.path.join(self.src, "app", "m.py"), "w") as f:
            f.write("DIRTY\n")
        ex = FakeExecutor(driver_result={"yielded_lines": 7})
        self.assertEqual(self.go(ex), 0)
        with open(os.path.join(self.work, "wt", "app", "m.py")) as f:
            self.assertEqual(f.read(), "a = 1\nb = 2\nc = 3\n")


class HelperTests(unittest.TestCase):
    def test_pytest_summary_line(self):
        text = "...\n=== short test summary ===\nFAILED x\n17 failed, 2009 passed, 15 skipped in 540.12s (0:09:00)\n"
        self.assertEqual(run_batch.pytest_summary_line(text),
                         "17 failed, 2009 passed, 15 skipped in 540.12s (0:09:00)")
        self.assertEqual(run_batch.pytest_summary_line("nothing"), "no pytest summary line found")

    def test_node_summary_line(self):
        self.assertEqual(run_batch.node_summary_line("# tests 453\n# pass 441\n# fail 12\n"),
                         "# tests 453 # pass 441 # fail 12")

    def test_requirements_status_detects_each_file(self):
        tmp = tempfile.mkdtemp(prefix="b972-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for name, content in REQ.items():
            with open(os.path.join(tmp, name), "w") as f:
                f.write(content)
        baked = os.path.join(tmp, "baked")
        with open(baked, "w") as f:
            for name, content in REQ.items():
                f.write("%s  %s\n" % (hashlib.sha256(content.encode()).hexdigest(), name))
        self.assertEqual(run_batch.requirements_status({"commit": tmp}, baked)[0], "ok")
        with open(os.path.join(tmp, "requirements-dev.txt"), "a") as f:
            f.write("extra\n")
        status, problems = run_batch.requirements_status({"commit": tmp}, baked)
        self.assertEqual(status, "drift")
        self.assertEqual(problems, ["commit: requirements-dev.txt differs from the image"])
        self.assertEqual(run_batch.requirements_status({"commit": tmp}, baked + ".missing")[0], "drift")

    def test_shell_entrypoint_syntax_and_no_args_usage(self):
        path = os.path.join(BATCH_DIR, "entrypoint.sh")
        self.assertEqual(subprocess.run(["bash", "-n", path]).returncode, 0)
        r = subprocess.run(["bash", path], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage", r.stderr)


if __name__ == "__main__":
    unittest.main()
