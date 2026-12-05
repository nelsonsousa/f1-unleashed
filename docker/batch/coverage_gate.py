import re
import subprocess

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def parse_added_lines(diff_text, prefix="app/", suffix=".py"):
    added = {}
    path = None
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            path = target[2:] if target.startswith("b/") else None
            if path is not None and not (path.startswith(prefix) and path.endswith(suffix)):
                path = None
            continue
        m = _HUNK.match(line)
        if m and path:
            start = int(m.group(1))
            count = 1 if m.group(2) is None else int(m.group(2))
            if count:
                added.setdefault(path, set()).update(range(start, start + count))
    return added


def changed_lines(git_dir, base_sha, head_sha, pathspec="app"):
    out = subprocess.run(["git", "--git-dir", str(git_dir), "diff", "-U0", "--no-color",
                          "--no-ext-diff", base_sha, head_sha, "--", pathspec],
                         capture_output=True, check=True).stdout.decode("utf-8", "replace")
    return parse_added_lines(out, prefix=pathspec.rstrip("/") + "/")


def project_percent(cov):
    return float(cov.get("totals", {}).get("percent_covered", 0.0))


def project_delta(head_cov, base_cov):
    return round(round(project_percent(head_cov), 1) - round(project_percent(base_cov), 1), 1)


def patch_coverage(cov, added):
    files = {}
    hit_total = exec_total = 0
    for path in sorted(added):
        entry = cov.get("files", {}).get(path)
        if entry is None:
            files[path] = {"hit": 0, "executable": 0, "uncovered": [], "in_report": False}
            continue
        executed = set(entry.get("executed_lines", []))
        missing = set(entry.get("missing_lines", []))
        hit = sorted(added[path] & executed)
        uncovered = sorted(added[path] & missing)
        files[path] = {"hit": len(hit), "executable": len(hit) + len(uncovered),
                       "uncovered": uncovered, "in_report": True}
        hit_total += len(hit)
        exec_total += len(hit) + len(uncovered)
    percent = 100.0 if exec_total == 0 else 100.0 * hit_total / exec_total
    return {"files": files, "hit": hit_total, "executable": exec_total, "percent": percent}


def is_critical(path, patterns):
    for pat in patterns:
        if pat.endswith("/**"):
            if path.startswith(pat[:-3] + "/"):
                return True
        elif path == pat:
            return True
    return False


def branch_keys_present(cov):
    files = cov.get("files", {})
    return bool(files) and all("executed_branches" in f and "missing_branches" in f
                               for f in files.values())


def critical_branch_coverage(cov, added, patterns):
    hit = total = 0
    files = {}
    for path in sorted(added):
        if not is_critical(path, patterns):
            continue
        entry = cov.get("files", {}).get(path, {})
        executed = [b for b in entry.get("executed_branches", []) if b[0] in added[path]]
        missing = [b for b in entry.get("missing_branches", []) if b[0] in added[path]]
        files[path] = {"hit": len(executed), "total": len(executed) + len(missing),
                       "missing": sorted(tuple(b) for b in missing)}
        hit += len(executed)
        total += len(executed) + len(missing)
    return {"files": files, "hit": hit, "total": total,
            "percent": 100.0 if total == 0 else 100.0 * hit / total,
            "vacuous": total == 0}


def baseline_summary(head_cov, base_cov):
    return {
        "project_percent_head": round(project_percent(head_cov), 1),
        "project_percent_baseline": round(project_percent(base_cov), 1),
        "delta": project_delta(head_cov, base_cov),
        "files": {p: round(f.get("summary", {}).get("percent_covered", 0.0), 1)
                  for p, f in sorted(head_cov.get("files", {}).items())},
    }
