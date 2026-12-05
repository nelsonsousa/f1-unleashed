import compare

STATIC_UNVERIFIED = [
    "Browser tests (playwright based): skipped or failing in the image, not exercised.",
    "A real live session: only recorded captures are replayed.",
    "ffmpeg dependent tests: not exercised unless ffmpeg is present in the image.",
    "real_data tests: skipped by conftest.",
    "JS coverage (scripts/js_coverage.sh): not part of the batch image.",
]

_FAIL = "FAIL"
_PASS = "PASS"
_NA = "NOT MEASURED"


def _gate(name, value, threshold, ok, note=""):
    return {"name": name, "value": value, "threshold": threshold, "ok": ok, "note": note}


def evaluate(run, gates):
    out = []
    out.append(_gate("no new pytest failures", len(run["pytest_diff"]["new"]), "0",
                     len(run["pytest_diff"]["new"]) == 0))
    out.append(_gate("no new node failures", len(run["node_diff"]["new"]), "0",
                     len(run["node_diff"]["new"]) == 0))
    bad = [s["name"] for s in run["scenarios"] if s.get("error") or s.get("diffs")]
    out.append(_gate("scenarios match expectation", "%d of %d differ" % (len(bad), len(run["scenarios"])),
                     "0 differ", not bad, ", ".join(bad)))
    dirty = [t for t, r in run["integrity"].items() if not r["unchanged"]]
    out.append(_gate("tested trees unchanged", ", ".join(dirty) or "unchanged", "unchanged", not dirty))
    patch = run["patch"]
    out.append(_gate("patch coverage", "%d/%d = %.1f%%" % (patch["hit"], patch["executable"], patch["percent"]),
                     ">= %.1f%%" % gates["patch_min"], patch["percent"] >= gates["patch_min"]))
    if run.get("delta") is None:
        out.append(_gate("project coverage not decreased", "n/a", ">= %.1f" % gates["project_delta_min"], None,
                         "no baseline coverage in this run"))
    else:
        out.append(_gate("project coverage not decreased", "%+.1f" % run["delta"],
                         ">= %.1f" % gates["project_delta_min"], run["delta"] >= gates["project_delta_min"]))
    crit = run["critical"]
    note = "no changed critical-path lines, vacuously true" if crit["vacuous"] else ""
    out.append(_gate("branch coverage on changed critical-path lines",
                     "%d/%d = %.1f%%" % (crit["hit"], crit["total"], crit["percent"]),
                     ">= %.1f%%" % gates["critical_branch_min"],
                     crit["percent"] >= gates["critical_branch_min"], note))
    if run["req_status"] == "ok":
        out.append(_gate("requirements match image", "ok", "ok", True))
    elif run.get("allow_req_drift"):
        out.append(_gate("requirements match image", "drift allowed by flag", "ok", True, "see Unverified"))
    else:
        out.append(_gate("requirements match image", "REQUIREMENTS DRIFT: rebuild the image from %s"
                         % run["head"]["short"], "ok", False))
    return out


def exit_code(gate_results):
    return 1 if any(g["ok"] is False for g in gate_results) else 0


def _status(ok):
    return _NA if ok is None else (_PASS if ok else _FAIL)


def _list(title, items, limit=None):
    if not items:
        return ["%s: none" % title]
    shown = items if limit is None else items[:limit]
    lines = ["%s (%d):" % (title, len(items))] + ["- %s" % i for i in shown]
    if limit is not None and len(items) > limit:
        lines.append("- ... %d more in raw outputs" % (len(items) - limit))
    return lines


def _suite_section(title, diff, head_line, base_line):
    lines = ["## Failing set comparison (%s)" % title, ""]
    lines.append("- commit: %s (%d failing)" % (head_line, diff["head_failing"]))
    lines.append("- baseline: %s (%d failing)" % (base_line, diff["baseline_failing"]))
    lines.append("")
    for name, key in (("NEW failures", "new"), ("Fixed vs baseline", "fixed"),
                      ("Gone (deleted or renamed, not fixed)", "gone"),
                      ("Skipped now", "skipped_now"), ("Failing on both", "both")):
        lines += _list(name, diff[key]) + [""]
    return lines


def render(run, gates, results):
    head, base = run["head"], run["base"]
    L = ["# Verification output: %s vs %s" % (head["short"], base["short"]), ""]
    L += [
        "- generated: %s" % run["generated"],
        "- commit: %s (tree %s)" % (head["sha"], head["tree"]),
        "- baseline: %s (tree %s), mode: %s" % (base["sha"], base["tree"], run["baseline_mode"]),
        "- source: git objects, dirty files in tested trees: %d" % run["dirty_files"],
        "- image build: %s" % run["image_build"],
        "- requirements: %s" % run["req_status"],
        "- cpus: %s, wall time: %.0f s" % (run["cpus"], run["wall_seconds"]),
        "",
        "## Commands", "", "```",
    ]
    for c in run["commands"]:
        L.append("$ %s" % c["cmd"])
        L.append(c["tail"].rstrip())
    L += ["```", ""]
    L += _suite_section("pytest", run["pytest_diff"], run["pytest_line_head"], run["pytest_line_base"])
    L += _suite_section("node", run["node_diff"], run["node_line_head"], run["node_line_base"])
    patch, crit = run["patch"], run["critical"]
    L += ["## Changed-line coverage (app/*.py, added lines vs %s)" % base["short"], ""]
    for path, f in patch["files"].items():
        extra = "" if f["in_report"] else " (file not in coverage report)"
        unc = (" uncovered: " + ",".join(str(n) for n in f["uncovered"])) if f["uncovered"] else ""
        L.append("- %s: %d/%d%s%s" % (path, f["hit"], f["executable"], unc, extra))
    L += ["",
          "patch coverage: %d/%d = %.1f%%" % (patch["hit"], patch["executable"], patch["percent"]),
          "project coverage: commit %s, baseline %s, delta %s" % (
              run["project_head"], run["project_base"],
              "n/a" if run.get("delta") is None else "%+.1f" % run["delta"]),
          "branch coverage on changed critical-path lines: %d/%d%s" % (
              crit["hit"], crit["total"], " (vacuous, none changed)" if crit["vacuous"] else ""),
          ""]
    for path, f in crit["files"].items():
        if f["missing"]:
            L.append("- %s missing branches: %s" % (path, ", ".join("%d->%d" % tuple(b) for b in f["missing"])))
    L += ["", "## Scenarios", "", "| scenario | kind | mode | result |", "|---|---|---|---|"]
    for s in run["scenarios"]:
        res = "FAIL" if (s.get("error") or s.get("diffs")) else "PASS"
        L.append("| %s | %s | %s | %s |" % (s["name"], s["kind"], s.get("mode", ""), res))
    for s in run["scenarios"]:
        if s.get("error"):
            L += ["", "%s error: %s" % (s["name"], s["error"])]
        elif s.get("diffs"):
            L += ["", "%s differences:" % s["name"], "```", compare.format_diffs(s["diffs"]), "```"]
    L += ["", "## Tree integrity", ""]
    for tree, r in run["integrity"].items():
        if r["unchanged"]:
            L.append("- %s: unchanged" % tree)
        else:
            L.append("- %s: modified %s, missing %s, extra %s" % (tree, r["modified"], r["missing"], r["extra"]))
    L += ["", "## Environment drift (informational)", ""]
    d = run.get("drift")
    if not d:
        L.append("not computed in this run")
    else:
        for suite_name in ("pytest", "node"):
            s = d.get(suite_name, {"added": [], "removed": []})
            L.append("- %s: %d failing now but not in the stored list, %d stored but not failing" % (
                suite_name, len(s["added"]), len(s["removed"])))
    L += ["", "## Gates", "", "| gate | value | threshold | result |", "|---|---|---|---|"]
    for g in results:
        note = " (%s)" % g["note"] if g["note"] else ""
        L.append("| %s | %s%s | %s | %s |" % (g["name"], g["value"], note, g["threshold"], _status(g["ok"])))
    failed = [g["name"] for g in results if g["ok"] is False]
    L += ["", "## Verdict", "",
          "FAIL: %s" % "; ".join(failed) if failed else "PASS: every measured gate passed", ""]
    L += ["Raw outputs: %s" % run["raw_dir"], "Coverage baseline: %s" % run["coverage_baseline"], ""]
    L += ["## Unverified", ""]
    items = list(STATIC_UNVERIFIED) + list(run.get("unverified_extra", []))
    items += ["Gate not measured: %s (%s)" % (g["name"], g["note"]) for g in results if g["ok"] is None]
    if run["req_status"] != "ok" and run.get("allow_req_drift"):
        items.append("Requirements drift allowed by flag: dependencies in the image may differ from the commit.")
    L += ["- %s" % i for i in items]
    return "\n".join(L) + "\n"
