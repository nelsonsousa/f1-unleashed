import argparse
import collections
import json
import sqlite3
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent.parent.parent / "data"
EVENT = "2026/Silverstone_2026-07-05"
BASE_HOMES = ["dockerData-1991", "dockerData-1990", "dockerData-1988"]
BASE_DB = {"Sprint": DATA / "cpu-test-db" / "Sprint-session-processor.sqlite"}
NUM_TOL = 1e-9


def flatten(v, prefix=""):
    if isinstance(v, dict):
        for k in sorted(v):
            yield from flatten(v[k], f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(v, list):
        for i, x in enumerate(v):
            yield from flatten(x, f"{prefix}[{i}]")
    else:
        yield prefix, v


def json_diff(a_path, b_path):
    if a_path.read_bytes() == b_path.read_bytes():
        return "identical bytes"
    fa, fb = dict(flatten(json.loads(a_path.read_text()))), dict(flatten(json.loads(b_path.read_text())))
    keys = set(fa) | set(fb)
    diff, worst = [], 0.0
    for k in sorted(keys):
        x, y = fa.get(k, "<absent>"), fb.get(k, "<absent>")
        if x == y:
            continue
        if isinstance(x, (int, float)) and isinstance(y, (int, float)) and not isinstance(x, bool):
            d = abs(x - y)
            if d <= NUM_TOL:
                continue
            worst = max(worst, d)
        diff.append((k, x, y))
    if not diff:
        return "identical values"
    sample = "; ".join(f"{k}: {x} vs {y}" for k, x, y in diff[:4])
    return f"{len(diff)} of {len(keys)} fields differ, max numeric delta {worst:.6g}. e.g. {sample}"


def compare_analysis(run_dir, session, out):
    new = run_dir / session / "analysis" / EVENT / session
    out.append(f"### Analysis files, {session}")
    if not new.is_dir():
        out.append(f"No analysis folder at {new}")
        return
    for home in BASE_HOMES:
        name, root = home if isinstance(home, tuple) else (home, DATA / home)
        base = (root / "analysis" if isinstance(home, str) else root / session / "analysis") / EVENT / session
        if not base.is_dir():
            continue
        for f in sorted(new.glob("*.json")):
            b = base / f.name
            out.append(f"- vs {name} `{f.name}`: " + (json_diff(b, f) if b.is_file() else "not in baseline"))
    out.append("")


def rows_by_topic(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    rows = collections.defaultdict(list)
    for off, topic, data in con.execute("SELECT offset_ms, topic, data FROM messages ORDER BY rowid"):
        rows[topic].append((off, data))
    con.close()
    return rows


def compare_db(run_dir, session, out):
    out.append(f"### Session database, {session}")
    new_db = run_dir / session / "session.sqlite"
    base_db = BASE_DB.get(session)
    if not new_db.is_file():
        out.append("No session.sqlite in the run")
        return
    if base_db is None or not base_db.is_file():
        out.append("No stored baseline database for this session (the earlier runs' databases were not kept). Analysis files above are the only comparison.")
        out.append("")
        return
    a, b = rows_by_topic(base_db), rows_by_topic(new_db)
    out.append(f"Baseline `{base_db.name}`: {sum(map(len, a.values()))} rows. New: {sum(map(len, b.values()))} rows.")
    out.append("")
    out.append("| topic | baseline | new | same payload | different payload | offset jitter max ms | offset jitter mean ms |")
    out.append("|---|---|---|---|---|---|---|")
    only_a, only_b = [], []
    for t in sorted(set(a) | set(b)):
        ra, rb = a.get(t), b.get(t)
        if ra is None:
            only_b.append(f"{t} ({len(rb)})")
            continue
        if rb is None:
            only_a.append(f"{t} ({len(ra)})")
            continue
        same = diff = 0
        jit = []
        for (oa, da), (ob, db) in zip(ra, rb):
            if da == db:
                same += 1
                jit.append(abs(oa - ob))
            else:
                diff += 1
        jmax = max(jit) if jit else 0
        jmean = sum(jit) / len(jit) if jit else 0
        flag = "" if (diff == 0 and len(ra) == len(rb)) else " **"
        out.append(f"| {t}{flag} | {len(ra)} | {len(rb)} | {same} | {diff} | {jmax} | {jmean:.1f} |")
    out.append("")
    out.append("Only in baseline: " + (", ".join(only_a) or "none"))
    out.append("Only in new: " + (", ".join(only_b) or "none"))
    out.append("")


def baseline_cpu(session):
    res = []
    for home in [h for h in BASE_HOMES if isinstance(h, str)]:
        p = DATA / home / "metrics" / "processors-2026-11-19.jsonl"
        if p.is_file():
            for line in p.read_text().splitlines():
                d = json.loads(line)
                if d.get("session") == session:
                    res.append(f"{home}: {d['session_cpu_s']:.0f} s CPU for {d['messages']} messages (per-handler profiler on)")
    return res


def cpu_report(run_dir, session, out):
    out.append(f"### CPU, {session}")
    runj = run_dir / session / "run.json"
    if runj.is_file():
        r = json.loads(runj.read_text())
        out.append(f"Run: wall {r['wall_s']:.0f} s, CPU {r['cpu_total_s']:.0f} s (user {r['cpu_user_s']:.0f}, sys {r['cpu_sys_s']:.0f}), peak RSS {r['maxrss_mb']:.0f} MB, load at start {r['loadavg_start']}, end {r['loadavg_end']}, {r['cpu_count']} cpus, status {r['db_status']}, rows {r['rows']}")
    for line in baseline_cpu(session):
        out.append(f"Earlier run, {line}")
    profs = sorted((run_dir / session).glob("session-profile-*.json"))
    if not profs:
        out.append("No session profile found")
        out.append("")
        return
    p = json.loads(profs[-1].read_text())
    out.append(f"Profile: wall {p['wall_s']:.0f} s, CPU {p['user_s'] + p['sys_s']:.0f} s, utilisation {100 * (p['cpu_utilisation'] or 0):.0f}%, messages {p['messages']}, sampler {p['sampler']}")
    io, psi = p["io"], p["psi_us"]
    out.append(f"I/O: read {io.get('rchar', 0) / 1e6:.0f} MB, written {io.get('wchar', 0) / 1e6:.0f} MB, disk read {io.get('read_bytes', 0) / 1e6:.0f} MB, disk write {io.get('write_bytes', 0) / 1e6:.0f} MB, db {(p['db_bytes'] or 0) / 1e6:.0f} MB; pressure io some {psi.get('io_some_us', 0) / 1e6:.1f} s, cpu some {psi.get('cpu_some_us', 0) / 1e6:.1f} s; context switches voluntary {p['ctx_voluntary']}, involuntary {p['ctx_involuntary']}")
    out.append("")
    out.append("Phases of the main loop (thread CPU is the loop thread; blocked = wall minus CPU):")
    out.append("")
    out.append("| phase | wall s | thread CPU s | blocked s | calls |")
    out.append("|---|---|---|---|---|")
    for k, v in sorted(p["phases"].items(), key=lambda kv: -kv[1]["wall_s"]):
        out.append(f"| {k} | {v['wall_s']:.1f} | {v['thread_cpu_s']:.1f} | {v['blocked_s']:.1f} | {v['calls']} |")
    out.append("")
    out.append("Threads by CPU: " + ", ".join(f"{k} {v:.1f} s" for k, v in sorted(p["threads_cpu_s"].items(), key=lambda kv: -kv[1])[:8]) + f"; native threads without a Python frame {p['native_threads_cpu_s']:.1f} s")
    out.append("")
    cpu = collections.Counter(p["folded_cpu_ns"]) if p["sampler"]["cpu_attributed"] else None
    if cpu:
        total = sum(cpu.values()) or 1
        by_file, by_proc = collections.Counter(), collections.Counter()
        for key, ns in cpu.items():
            frames = key.split(";")[1:]
            if not frames:
                continue
            by_file[frames[-1].split(":")[0]] += ns
            proc = next((f.split(":")[0] for f in frames if "/processors/" in f), None)
            by_proc[proc or "(outside processors)"] += ns
        out.append(f"Sampled CPU by leaf file (share of {total / 1e9:.0f} s sampled):")
        out.append("")
        out.append("| file | s | % |")
        out.append("|---|---|---|")
        for f, ns in by_file.most_common(15):
            out.append(f"| {f} | {ns / 1e9:.1f} | {100 * ns / total:.1f} |")
        out.append("")
        out.append("Sampled CPU inside each processor (any frame of that file on the stack):")
        out.append("")
        out.append("| processor | s | % |")
        out.append("|---|---|---|")
        for f, ns in by_proc.most_common(15):
            out.append(f"| {f} | {ns / 1e9:.1f} | {100 * ns / total:.1f} |")
        out.append("")
    out.append("Top functions by self CPU:")
    out.append("")
    out.append("| function | s | % |")
    out.append("|---|---|---|")
    for r in p["top_self"][:20]:
        out.append(f"| {r['fn']} | {r['s']:.1f} | {r['pct']:.1f} |")
    out.append("")
    out.append("Top functions by inclusive CPU:")
    out.append("")
    out.append("| function | s | % |")
    out.append("|---|---|---|")
    for r in p["top_inclusive"][:20]:
        out.append(f"| {r['fn']} | {r['s']:.1f} | {r['pct']:.1f} |")
    out.append("")


def handler_report(run_dir, session, out):
    files = sorted((run_dir / session).glob("processors-*.jsonl"))
    if not files:
        return
    rows = [json.loads(l) for l in files[-1].read_text().splitlines() if l.strip()]
    rows = [r for r in rows if r.get("session") == session] or rows
    r = rows[-1]
    out.append(f"Per-handler CPU (profiler on, so totals are inflated): session {r['session_cpu_s']:.0f} s, in handlers {r['handlers_cpu_s']:.0f} s, outside handlers {r['outside_handlers_cpu_s']:.0f} s")
    out.append("")
    out.append("| handler | cpu s | calls | us per call |")
    out.append("|---|---|---|---|")
    for name, v in sorted(r["handlers"].items(), key=lambda kv: -kv[1]["cpu_s"])[:25]:
        out.append(f"| {name} | {v['cpu_s']:.2f} | {v['calls']} | {1e6 * v['cpu_s'] / max(v['calls'], 1):.1f} |")
    out.append("")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run_dir", nargs="?")
    ap.add_argument("--baseline", help="an earlier profile run folder; its databases and analysis files become the baseline")
    args = ap.parse_args()
    if args.baseline:
        base = Path(args.baseline)
        for sess in ("SprintQualifying", "Sprint"):
            BASE_DB[sess] = base / sess / "session.sqlite"
        BASE_HOMES.clear()
        BASE_HOMES.append(("run", base))
    root = DATA / "profile-runs"
    run_dir = Path(args.run_dir) if args.run_dir else sorted(root.iterdir())[-1]
    out = [f"# Silverstone profiled run: {run_dir.name}", ""]
    for session in ("SprintQualifying", "Sprint"):
        if not (run_dir / session).is_dir():
            continue
        out.append(f"## {session}")
        out.append("")
        compare_analysis(run_dir, session, out)
        compare_db(run_dir, session, out)
        cpu_report(run_dir, session, out)
        handler_report(run_dir, session, out)
    text = "\n".join(out)
    (run_dir / "REPORT.md").write_text(text)
    print(text)


if __name__ == "__main__":
    sys.exit(main())
