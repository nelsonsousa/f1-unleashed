import argparse
import concurrent.futures
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import compare
import coverage_gate
import gitexport
import report
import suite

REQ_FILES = ("requirements.txt", "requirements-dev.txt")
_SUMMARY = re.compile(r"\d+ (?:passed|failed|skipped|error|errors)\b.* in [\d.]+s")


class InfraError(Exception):
    pass


def load_gates(batch_dir):
    with open(os.path.join(batch_dir, "gates.json")) as f:
        return json.load(f)


def pytest_summary_line(text):
    for line in reversed(text.splitlines()):
        if _SUMMARY.search(line):
            return line.strip("= ").strip()
    return "no pytest summary line found"


def node_summary_line(text):
    c = suite.tap_counts(text)
    if not c:
        return "no node summary found"
    return "# tests %s # pass %s # fail %s" % (c.get("tests", "?"), c.get("pass", "?"), c.get("fail", "?"))


def requirements_hashes(tree):
    out = {}
    for name in REQ_FILES:
        path = os.path.join(tree, name)
        if os.path.exists(path):
            with open(path, "rb") as f:
                out[name] = hashlib.sha256(f.read()).hexdigest()
    return out


def read_baked_hashes(path):
    out = {}
    try:
        with open(path) as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2:
                    out[parts[1]] = parts[0]
    except FileNotFoundError:
        return None
    return out


def requirements_status(trees, baked_path):
    baked = read_baked_hashes(baked_path)
    if baked is None:
        return "drift", ["baked hash file %s missing" % baked_path]
    problems = []
    for label, tree in trees.items():
        got = requirements_hashes(tree)
        for name in REQ_FILES:
            if got.get(name) != baked.get(name):
                problems.append("%s: %s differs from the image" % (label, name))
    return ("ok", []) if not problems else ("drift", problems)


def load_scenarios(scn_dir):
    out = []
    for path in sorted(glob.glob(os.path.join(scn_dir, "*", "scenario.json"))):
        with open(path) as f:
            s = json.load(f)
        s["name"] = os.path.basename(os.path.dirname(path))
        s["_path"] = path
        out.append(s)
    return out


class Executor:
    def run_job(self, job):
        rc = 0
        with open(job["out"], "ab") as out:
            for argv in job["steps"]:
                out.write(("$ %s\n" % " ".join(argv)).encode())
                out.flush()
                r = subprocess.run(argv, cwd=job["cwd"], env=job["env"], stdout=out,
                                   stderr=subprocess.STDOUT)
                if r.returncode != 0 and rc == 0:
                    rc = r.returncode
        return rc

    def run_driver(self, argv, env):
        r = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=600)
        return r.returncode, r.stdout, r.stderr


def build_jobs(label, tree, raw, scratch, env_base):
    d = os.path.join(raw, label)
    os.makedirs(d, exist_ok=True)
    py = sys.executable
    env = dict(env_base, COVERAGE_FILE=os.path.join(scratch, label + ".cov"),
               F1UNLEASHED_DATA_HOME=os.path.join(scratch, label + "-home"))
    os.makedirs(env["F1UNLEASHED_DATA_HOME"], exist_ok=True)
    pytest_job = {
        "name": "pytest-" + label, "kind": "pytest", "label": label, "tree": tree, "cwd": tree, "env": env,
        "out": os.path.join(d, "pytest.out.txt"),
        "steps": [
            [py, "-m", "coverage", "run", "--branch", "--source=app", "-m", "pytest", "-p", "no:cacheprovider",
             "-q", "--tb=short", "-rf", "--junitxml=" + os.path.join(d, "pytest.xml")],
            [py, "-m", "coverage", "json", "-o", os.path.join(d, "coverage.json")],
        ],
    }
    node_files = sorted(glob.glob(os.path.join(tree, "tests", "*.mjs")))
    node_job = {
        "name": "node-" + label, "kind": "node", "label": label, "tree": tree, "cwd": tree,
        "env": dict(env_base), "out": os.path.join(d, "node.tap"),
        "steps": [["node", "--test", "--test-reporter=tap"] + [os.path.relpath(f, tree) for f in node_files]],
    }
    return [pytest_job, node_job]


def _read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _load_json(path):
    with open(path) as f:
        return json.load(f)


def run_scenario(scn, tree, fixtures, scratch, ex, env):
    py = sys.executable
    kind = scn.get("kind")
    home = os.path.join(scratch, "scn-" + scn["name"])
    result = {"name": scn["name"], "kind": kind, "mode": scn.get("ics_mode", ""), "diffs": [], "error": None}
    if kind not in ("live", "ics"):
        result["error"] = "unknown scenario kind: %s" % kind
        return result
    driver = os.path.join(HERE, "feeds", "scenario_%s.py" % kind)
    argv = [py, driver, "--tree", tree, "--scenario", scn["_path"], "--fixtures", fixtures, "--data-home", home]
    rc, out, err = ex.run_driver(argv, env)
    lines = [l for l in out.strip().splitlines() if l.strip()]
    if rc != 0 or not lines:
        result["error"] = "driver exit %s: %s" % (rc, (err or out)[-400:])
        return result
    try:
        actual = json.loads(lines[-1])
    except ValueError:
        result["error"] = "driver output is not JSON: %s" % lines[-1][:200]
        return result
    result["diffs"] = compare.compare(scn.get("expect", {}), actual, scn.get("normalisers"))
    return result


def parse_args(argv, batch_dir):
    gates = load_gates(batch_dir)
    ap = argparse.ArgumentParser(prog="run_batch", allow_abbrev=False)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--baseline", default=gates["baseline_default"])
    ap.add_argument("--repo", default="/repo.git")
    ap.add_argument("--out", default="/out")
    ap.add_argument("--work", default="/work")
    ap.add_argument("--cpus", default="unspecified")
    ap.add_argument("--no-baseline-run", action="store_true")
    ap.add_argument("--update-expectations", action="store_true")
    ap.add_argument("--allow-req-drift", action="store_true")
    ap.add_argument("--skip-scenarios", action="store_true")
    ap.add_argument("--req-hash-file", default="/opt/batch/req.sha256")
    return ap.parse_args(argv), gates


def run(args, gates, batch_dir=HERE, ex=None):
    ex = ex or Executor()
    started = time.time()
    if not args.commit.strip():
        print("ERROR: --commit is empty (BATCH_COMMIT unset?): pass a full commit SHA", file=sys.stderr)
        return 2
    if args.commit == "HEAD":
        print("ERROR: --commit HEAD is a symbolic ref and cannot be resolved correctly inside the "
              "container (the shared git dir's HEAD is not your checkout's): pass a full commit SHA "
              "or use docker/batch/run.sh", file=sys.stderr)
        return 2
    try:
        head_sha = gitexport.resolve_ref(args.repo, args.commit)
        base_sha = gitexport.resolve_ref(args.repo, args.baseline)
    except gitexport.RefError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2

    out = args.out
    raw = os.path.join(out, "raw")
    scratch = os.path.join(args.work, "scratch")
    trees = {"commit": os.path.join(args.work, "wt")}
    do_base = not args.no_baseline_run
    if do_base:
        trees["baseline"] = os.path.join(args.work, "base")
    for d in (out, raw, scratch):
        os.makedirs(d, exist_ok=True)

    manifests = {}
    for label, sha in (("commit", head_sha), ("baseline", base_sha)):
        if label in trees:
            gitexport.export_tree(args.repo, sha, trees[label])
            manifests[label] = gitexport.tree_manifest(args.repo, sha)

    req_status, req_problems = requirements_status(trees, args.req_hash_file)
    if req_status != "ok" and not args.allow_req_drift:
        short = head_sha[:7]
        msg = "REQUIREMENTS DRIFT: rebuild the image from %s (%s)" % (short, "; ".join(req_problems))
        print("ERROR: " + msg, file=sys.stderr)
        with open(os.path.join(out, "error.txt"), "w") as f:
            f.write(msg + "\n")
        return 2

    env_base = {k: v for k, v in os.environ.items()}
    env_base.update({"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"})
    jobs = []
    for label, tree in trees.items():
        jobs += build_jobs(label, tree, raw, scratch, env_base)

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        codes = dict(zip((j["name"] for j in jobs), pool.map(ex.run_job, jobs)))

    pytest_res, node_res, pytest_line, node_line, commands = {}, {}, {}, {}, []
    for label, tree in trees.items():
        xml = os.path.join(raw, label, "pytest.xml")
        if not os.path.exists(xml):
            raise InfraError("pytest produced no junit xml for %s (exit %s); see %s" % (
                label, codes.get("pytest-" + label), os.path.join(raw, label, "pytest.out.txt")))
        pytest_res[label] = suite.parse_junit(_read(xml))
        text = _read(os.path.join(raw, label, "pytest.out.txt"))
        pytest_line[label] = pytest_summary_line(text)
        tap = _read(os.path.join(raw, label, "node.tap"))
        node_res[label] = suite.parse_tap(tap, root=tree)
        node_line[label] = node_summary_line(tap)
        commands.append({"cmd": "pytest (coverage --branch) in %s, exit %s" % (label, codes.get("pytest-" + label)),
                         "tail": pytest_line[label]})
        commands.append({"cmd": "node --test --test-reporter=tap tests/*.mjs in %s, exit %s" % (label, codes.get("node-" + label)),
                         "tail": node_line[label]})

    exp_dir = os.path.join(batch_dir, "expectations")
    stored_py = suite.read_list(os.path.join(exp_dir, "known_failing_pytest.txt"))
    stored_node = suite.read_list(os.path.join(exp_dir, "known_failing_node.txt"))
    unverified = []
    if do_base:
        base_py, base_node = pytest_res["baseline"], node_res["baseline"]
        base_py_line, base_node_line = pytest_line["baseline"], node_line["baseline"]
        mode = "run"
        drift = {"pytest": suite.drift(base_py, stored_py), "node": suite.drift(base_node, stored_node)}
    else:
        base_py, base_node = suite.results_from_list(stored_py), suite.results_from_list(stored_node)
        base_py_line = base_node_line = "stored known-failing list (no baseline run)"
        mode = "stored list"
        drift = None
        unverified.append("Baseline run skipped (--no-baseline-run): the failing-set diff used the stored lists, "
                          "which may not match this image's environment.")
    pytest_diff = suite.diff_failing(base_py, pytest_res["commit"])
    node_diff = suite.diff_failing(base_node, node_res["commit"])

    head_cov = _load_json(os.path.join(raw, "commit", "coverage.json"))
    base_cov = _load_json(os.path.join(raw, "baseline", "coverage.json")) if do_base else None
    if not coverage_gate.branch_keys_present(head_cov):
        unverified.append("coverage.json lacks executed_branches/missing_branches: critical-path branch "
                          "coverage is not meaningful with this coverage version.")
    added = coverage_gate.changed_lines(args.repo, base_sha, head_sha)
    patch = coverage_gate.patch_coverage(head_cov, added)
    critical = coverage_gate.critical_branch_coverage(head_cov, added, gates["critical_paths"])
    delta = coverage_gate.project_delta(head_cov, base_cov) if base_cov else None
    cov_baseline = coverage_gate.baseline_summary(head_cov, base_cov or {"totals": {"percent_covered": 0.0}})
    if not base_cov:
        cov_baseline["project_percent_baseline"] = None
        cov_baseline["delta"] = None
    cov_baseline_path = os.path.join(out, "coverage-baseline.json")
    with open(cov_baseline_path, "w") as f:
        json.dump(cov_baseline, f, indent=2, sort_keys=True)

    scenarios = []
    if args.skip_scenarios:
        unverified.append("Scenarios skipped (--skip-scenarios).")
    else:
        fixtures = os.path.join(batch_dir, "fixtures")
        for scn in load_scenarios(os.path.join(batch_dir, "scenarios")):
            scenarios.append(run_scenario(scn, trees["commit"], fixtures, scratch, ex, env_base))

    integrity = {}
    for label, tree in trees.items():
        integrity[label] = gitexport.verify_tree_unchanged(manifests[label], tree)

    if args.update_expectations:
        upd = os.path.join(out, "expectations")
        os.makedirs(upd, exist_ok=True)
        suite.write_list(os.path.join(upd, "known_failing_pytest.txt"), suite.failing(base_py) if do_base else stored_py)
        suite.write_list(os.path.join(upd, "known_failing_node.txt"), suite.failing(base_node) if do_base else stored_node)
        unverified.append("Updated expectation lists written to %s for review; the baked lists were not changed." % upd)

    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run_data = {
        "head": {"sha": head_sha, "short": head_sha[:7], "tree": gitexport.tree_hash(args.repo, head_sha)},
        "base": {"sha": base_sha, "short": base_sha[:7], "tree": gitexport.tree_hash(args.repo, base_sha)},
        "generated": now, "baseline_mode": mode,
        "dirty_files": sum(gitexport.dirty_file_count(t) for t in trees.values()),
        "image_build": os.environ.get("F1_BATCH_BUILD_ID", "unknown"),
        "req_status": req_status, "allow_req_drift": args.allow_req_drift,
        "cpus": args.cpus, "wall_seconds": time.time() - started,
        "commands": commands,
        "pytest_diff": pytest_diff, "node_diff": node_diff,
        "pytest_line_head": pytest_line["commit"], "pytest_line_base": base_py_line,
        "node_line_head": node_line["commit"], "node_line_base": base_node_line,
        "patch": patch, "critical": critical,
        "project_head": "%.1f" % coverage_gate.project_percent(head_cov),
        "project_base": "n/a" if base_cov is None else "%.1f" % coverage_gate.project_percent(base_cov),
        "delta": delta, "scenarios": scenarios, "integrity": integrity, "drift": drift,
        "raw_dir": raw, "coverage_baseline": cov_baseline_path, "unverified_extra": unverified,
    }
    results = report.evaluate(run_data, gates)
    with open(os.path.join(out, "report.md"), "w") as f:
        f.write(report.render(run_data, gates, results))
    code = report.exit_code(results)
    failed = [g["name"] for g in results if g["ok"] is False]
    print("report: %s" % os.path.join(out, "report.md"))
    print("verdict: %s" % ("PASS" if code == 0 else "FAIL: " + "; ".join(failed)))
    return code


def main(argv=None, ex=None):
    args, gates = parse_args(argv if argv is not None else sys.argv[1:], HERE)
    try:
        return run(args, gates, HERE, ex)
    except InfraError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    except Exception:
        tb = traceback.format_exc()
        print(tb, file=sys.stderr)
        try:
            os.makedirs(args.out, exist_ok=True)
            with open(os.path.join(args.out, "error.txt"), "w") as f:
                f.write(tb)
        except OSError:
            pass
        return 2


if __name__ == "__main__":
    sys.exit(main())
