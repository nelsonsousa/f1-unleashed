import re
import xml.etree.ElementTree as ET

FAILED = "failed"
PASSED = "passed"
SKIPPED = "skipped"

_TAP_RESULT = re.compile(r"^(\s*)(not ok|ok) \d+ - (.*)$")
_TAP_SUBTEST = re.compile(r"^(\s*)# Subtest: (.*)$")
_TAP_DIRECTIVE = re.compile(r"\s+#\s*(SKIP|TODO)\b.*$", re.IGNORECASE)
_TAP_COUNT = re.compile(r"^# (tests|pass|fail|skipped|cancelled|todo) (\d+)\s*$")


def _dedupe(results, key, outcome):
    if key not in results:
        results[key] = outcome
        return
    n = 2
    while "%s #%d" % (key, n) in results:
        n += 1
    results["%s #%d" % (key, n)] = outcome


def parse_junit(xml_text):
    root = ET.fromstring(xml_text)
    results = {}
    for case in root.iter("testcase"):
        key = "%s::%s" % (case.get("classname", ""), case.get("name", ""))
        if case.find("failure") is not None or case.find("error") is not None:
            outcome = FAILED
        elif case.find("skipped") is not None:
            outcome = SKIPPED
        else:
            outcome = PASSED
        _dedupe(results, key, outcome)
    return results


def parse_tap(text, root=None):
    results = {}
    names = {}
    for raw in text.splitlines():
        m = _TAP_SUBTEST.match(raw)
        if m:
            names[len(m.group(1)) // 4] = m.group(2).strip()
            continue
        m = _TAP_RESULT.match(raw)
        if not m:
            continue
        level = len(m.group(1)) // 4
        name = _TAP_DIRECTIVE.sub("", m.group(3)).strip()
        skipped = bool(_TAP_DIRECTIVE.search(m.group(3)))
        parts = [names[l] for l in range(level) if l in names] + [name]
        if root:
            parts = [p.replace(root.rstrip("/") + "/", "") for p in parts]
        outcome = FAILED if m.group(2) == "not ok" else (SKIPPED if skipped else PASSED)
        _dedupe(results, " > ".join(parts), outcome)
    return results


def tap_counts(text):
    counts = {}
    for line in text.splitlines():
        m = _TAP_COUNT.match(line)
        if m:
            counts[m.group(1)] = int(m.group(2))
    return counts


def summarise(results):
    counts = {"total": len(results), PASSED: 0, FAILED: 0, SKIPPED: 0}
    for outcome in results.values():
        counts[outcome] += 1
    return counts


def failing(results):
    return {k for k, v in results.items() if v == FAILED}


def diff_failing(baseline, head):
    base_f, head_f = failing(baseline), failing(head)
    gone = sorted(k for k in base_f if k not in head)
    fixed = sorted(k for k in base_f if head.get(k) == PASSED)
    skipped_now = sorted(k for k in base_f if head.get(k) == SKIPPED)
    return {
        "new": sorted(head_f - base_f),
        "fixed": fixed,
        "gone": gone,
        "skipped_now": skipped_now,
        "both": sorted(head_f & base_f),
        "baseline_failing": len(base_f),
        "head_failing": len(head_f),
    }


def read_list(path):
    try:
        with open(path) as f:
            return {l.rstrip("\n") for l in f if l.strip() and not l.startswith("#")}
    except FileNotFoundError:
        return set()


def write_list(path, items):
    with open(path, "w") as f:
        for item in sorted(items):
            f.write(item + "\n")


def results_from_list(items):
    return {k: FAILED for k in items}


def drift(baseline_results, stored):
    base_f = failing(baseline_results)
    return {"added": sorted(base_f - stored), "removed": sorted(stored - base_f)}
