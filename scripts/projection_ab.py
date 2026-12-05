import argparse
import asyncio
import json
import logging
import os
import resource
import shutil
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MAX_TOPICS_SHOWN = 25
MAX_DIFFS_PER_TOPIC = 4
CONTEXT_ROWS = 2


def _rss_mb():
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return r / (1048576 if sys.platform == "darwin" else 1024)


def _cpu():
    s = resource.getrusage(resource.RUSAGE_SELF)
    c = resource.getrusage(resource.RUSAGE_CHILDREN)
    return s.ru_utime, s.ru_stime, c.ru_utime, c.ru_stime


def stage_session(home, session_file, assets_dir, year):
    event = assets_dir.name
    session = session_file.parent.name
    event_dir = home / "cache" / str(year) / event
    session_dir = event_dir / session
    session_dir.mkdir(parents=True, exist_ok=True)
    for f in assets_dir.iterdir():
        if f.is_file():
            shutil.copy2(f, event_dir / f.name)
    shutil.copy2(session_file, session_dir / "live.jsonl")
    forecast = session_file.parent / "weather_forecast.jsonl"
    if forecast.is_file():
        shutil.copy2(forecast, session_dir / forecast.name)
    return session_dir


def run(args):
    os.environ["APP_PROJECTION"] = args.impl
    sys.path.insert(0, str(REPO))
    home = Path(os.environ["F1UNLEASHED_DATA_HOME"])
    session_dir = stage_session(home, Path(args.session_file), Path(args.assets_dir), args.year)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / f"app-{args.impl}.log"
    handler = logging.FileHandler(log_path)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    from app.processing import preprocessor
    from app.processing.database import transient_db_path
    from app.processing.file_reader import load_session_info_from_live_jsonl, parse_scheduled_start_utc
    from app.processing.normal_projection import projection_backend

    backend = projection_backend()
    active = "numpy" if backend is None else "c"
    if active != args.impl:
        print(f"ERROR: requested {args.impl} but the active projection backend is {active}", file=sys.stderr)
        return 3

    phases = {}
    original = preprocessor.run_end_of_session_analysis

    async def timed_analysis(path):
        t0, c0 = time.perf_counter(), sum(_cpu())
        try:
            await original(path)
        finally:
            phases["analysis_wall_s"] = time.perf_counter() - t0
            phases["analysis_cpu_s"] = sum(_cpu()) - c0

    preprocessor.run_end_of_session_analysis = timed_analysis

    scheduled = parse_scheduled_start_utc(load_session_info_from_live_jsonl(session_dir))
    load_start = os.getloadavg()
    cpu0 = _cpu()
    wall0 = time.perf_counter()
    pre = preprocessor.SessionPreProcessor(session_dir, "", scheduled_start_utc=scheduled)
    failed = None

    async def go():
        try:
            await pre.run(force=True)
        finally:
            pre.close()

    try:
        asyncio.run(go())
    except Exception as exc:
        failed = f"{type(exc).__name__}: {exc}"
    wall = time.perf_counter() - wall0
    cpu1 = _cpu()
    load_end = os.getloadavg()

    db_path = transient_db_path(session_dir)
    out_db = out_dir / f"session-{args.impl}.sqlite"
    rows = None
    status = None
    if db_path.exists():
        con = sqlite3.connect(str(db_path))
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        rows = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        got = con.execute("SELECT value FROM processing_meta WHERE key='status'").fetchone()
        status = got[0] if got else None
        con.close()
        shutil.copy2(db_path, out_db)
    report = {
        "impl": args.impl,
        "backend": active,
        "backend_library": str(getattr(backend, "path", "")) or None,
        "session_file": str(args.session_file),
        "wall_s": wall,
        "cpu_user_s": cpu1[0] - cpu0[0],
        "cpu_sys_s": cpu1[1] - cpu0[1],
        "cpu_children_s": (cpu1[2] - cpu0[2]) + (cpu1[3] - cpu0[3]),
        "cpu_total_s": sum(cpu1) - sum(cpu0),
        "maxrss_mb": _rss_mb(),
        "loadavg_start": [round(v, 2) for v in load_start],
        "loadavg_end": [round(v, 2) for v in load_end],
        "cpu_count": os.cpu_count(),
        "rows": rows,
        "db_status": status,
        "failed": failed,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        **{k: v for k, v in phases.items()},
    }
    (out_dir / f"run-{args.impl}.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report))
    return 1 if failed or status != "complete" else 0


def _rows_by_topic(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    out = {}
    for offset, topic, data in con.execute("SELECT offset_ms, topic, data FROM messages ORDER BY rowid"):
        out.setdefault(topic, []).append((offset, data))
    meta = dict(con.execute("SELECT key, value FROM processing_meta").fetchall())
    con.close()
    return out, meta


def _flatten(value, prefix=""):
    if isinstance(value, dict):
        for k in sorted(value):
            yield from _flatten(value[k], f"{prefix}.{k}" if prefix else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _flatten(v, f"{prefix}[{i}]")
    else:
        yield prefix, value


def _payload_diff(a, b, limit=8):
    try:
        fa, fb = dict(_flatten(json.loads(a))), dict(_flatten(json.loads(b)))
    except ValueError:
        return [("(not json)", a[:80], b[:80])]
    keys = sorted(set(fa) | set(fb))
    diffs = [(k, fa.get(k, "<absent>"), fb.get(k, "<absent>")) for k in keys if fa.get(k, "<absent>") != fb.get(k, "<absent>")]
    return diffs[:limit] + ([("...", f"{len(diffs) - limit} more", "")] if len(diffs) > limit else [])


def _max_numeric_diff(a, b):
    try:
        fa, fb = dict(_flatten(json.loads(a))), dict(_flatten(json.loads(b)))
    except ValueError:
        return None
    best = 0.0
    for k, va in fa.items():
        vb = fb.get(k)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)) and not isinstance(va, bool):
            best = max(best, abs(va - vb))
    return best


def compare(args):
    out_dir = Path(args.out_dir)
    ref = json.loads((out_dir / "run-numpy.json").read_text())
    new = json.loads((out_dir / "run-c.json").read_text())
    a_rows, a_meta = _rows_by_topic(out_dir / "session-numpy.sqlite")
    b_rows, b_meta = _rows_by_topic(out_dir / "session-c.sqlite")
    topics = sorted(set(a_rows) | set(b_rows))
    csv = ["topic,rows_numpy,rows_c,identical_payloads,different_payloads,only_numpy,only_c,order_only"]
    problems = []
    totals = {"rows_numpy": 0, "rows_c": 0, "identical": 0, "different": 0, "only_numpy": 0, "only_c": 0}
    for topic in topics:
        ra, rb = a_rows.get(topic, []), b_rows.get(topic, [])
        same = sum(1 for x, y in zip(ra, rb) if x == y)
        diff_pos = [i for i, (x, y) in enumerate(zip(ra, rb)) if x != y]
        only_a, only_b = max(0, len(ra) - len(rb)), max(0, len(rb) - len(ra))
        order_only = bool(diff_pos) and sorted(ra) == sorted(rb)
        csv.append(f"{topic},{len(ra)},{len(rb)},{same},{len(diff_pos)},{only_a},{only_b},{int(order_only)}")
        totals["rows_numpy"] += len(ra)
        totals["rows_c"] += len(rb)
        totals["identical"] += same
        totals["different"] += len(diff_pos)
        totals["only_numpy"] += only_a
        totals["only_c"] += only_b
        if diff_pos or only_a or only_b:
            problems.append((topic, ra, rb, diff_pos, only_a, only_b, order_only))
    (out_dir / "topics.csv").write_text("\n".join(csv) + "\n")

    meta_keys = sorted(set(a_meta) | set(b_meta))
    meta_diff = [(k, a_meta.get(k), b_meta.get(k)) for k in meta_keys if a_meta.get(k) != b_meta.get(k)]

    equal = not problems
    lines = ["# Projection A/B: numpy versus C kernel", ""]
    lines.append(f"Session file: `{ref['session_file']}`")
    lines.append("")
    lines.append(f"Verdict: **{'IDENTICAL' if equal else 'DIFFERENT'}** "
                 f"({totals['rows_numpy']} numpy rows, {totals['rows_c']} C rows, {len(topics)} topics, "
                 f"{totals['identical']} identical payloads, {totals['different']} differing payloads, "
                 f"{totals['only_numpy']} rows only in numpy, {totals['only_c']} only in C)")
    lines.append("")
    lines.append("## Runs (one at a time, same session, same machine)")
    lines.append("")
    lines.append("| | numpy | C |")
    lines.append("|---|---|---|")
    for label, key, fmt in (("backend", "backend", "{}"), ("wall s", "wall_s", "{:.1f}"),
                            ("CPU s (user+sys, incl. children)", "cpu_total_s", "{:.1f}"),
                            ("CPU user s", "cpu_user_s", "{:.1f}"), ("CPU sys s", "cpu_sys_s", "{:.1f}"),
                            ("CPU children s", "cpu_children_s", "{:.1f}"),
                            ("end-of-session analysis wall s", "analysis_wall_s", "{:.1f}"),
                            ("end-of-session analysis CPU s", "analysis_cpu_s", "{:.1f}"),
                            ("max RSS MB", "maxrss_mb", "{:.0f}"), ("rows", "rows", "{}"),
                            ("db status", "db_status", "{}"), ("load average start", "loadavg_start", "{}"),
                            ("load average end", "loadavg_end", "{}")):
        def cell(r):
            v = r.get(key)
            return "n/a" if v is None else fmt.format(v)
        lines.append(f"| {label} | {cell(ref)} | {cell(new)} |")
    if ref.get("wall_s") and new.get("wall_s"):
        lines.append("")
        lines.append(f"Wall ratio numpy/C: {ref['wall_s'] / new['wall_s']:.2f}x. "
                     f"CPU ratio numpy/C: {ref['cpu_total_s'] / new['cpu_total_s']:.2f}x. "
                     f"CPUs: {ref['cpu_count']}, platform {ref['platform']}, python {ref['python']}.")
    lines.append("")
    lines.append("Rows per topic: `topics.csv` (one line per topic, both counts and the equality columns).")
    lines.append("")
    if meta_diff:
        lines.append("## processing_meta differences")
        lines.append("")
        for k, x, y in meta_diff:
            lines.append(f"- `{k}`: numpy `{str(x)[:120]}` / C `{str(y)[:120]}`")
        lines.append("")
    if problems:
        lines.append(f"## Differences ({len(problems)} topics, first {min(len(problems), MAX_TOPICS_SHOWN)} shown)")
        lines.append("")
        for topic, ra, rb, diff_pos, only_a, only_b, order_only in problems[:MAX_TOPICS_SHOWN]:
            lines.append(f"### {topic}")
            lines.append("")
            lines.append(f"rows numpy {len(ra)}, C {len(rb)}; differing positions {len(diff_pos)}; "
                         f"only numpy {only_a}, only C {only_b}; same rows in a different order: {order_only}")
            for side, rows, extra in (("numpy", ra, only_a), ("C", rb, only_b)):
                for row in rows[len(rows) - extra:len(rows) - extra + MAX_DIFFS_PER_TOPIC] if extra else []:
                    lines.append("")
                    lines.append(f"Row only in {side}: offset_ms {row[0]}, `{row[1][:160]}`")
            for pos in diff_pos[:MAX_DIFFS_PER_TOPIC]:
                lines.append("")
                lines.append(f"Position {pos}, offset_ms numpy {ra[pos][0]} / C {rb[pos][0]}")
                lo, hi = max(0, pos - CONTEXT_ROWS), min(min(len(ra), len(rb)), pos + CONTEXT_ROWS + 1)
                lines.append("")
                lines.append("Neighbouring offsets (numpy | C): " + ", ".join(
                    f"{ra[i][0]}|{rb[i][0]}{'*' if ra[i] != rb[i] else ''}" for i in range(lo, hi)))
                md = _max_numeric_diff(ra[pos][1], rb[pos][1])
                if md is not None:
                    lines.append("")
                    lines.append(f"Largest numeric difference in this payload: {md:.3g}")
                lines.append("")
                for key, x, y in _payload_diff(ra[pos][1], rb[pos][1]):
                    lines.append(f"- `{key}`: numpy `{str(x)[:100]}` / C `{str(y)[:100]}`")
            lines.append("")
    (out_dir / "report.md").write_text("\n".join(lines) + "\n")
    summary = {"identical": equal, **totals, "topics": len(topics), "topics_with_differences": len(problems)}
    (out_dir / "report.json").write_text(json.dumps({"summary": summary, "numpy": ref, "c": new}, indent=1))
    print("\n".join(lines[:22]))
    return 0 if equal else 4


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--impl", required=True, choices=["numpy", "c"])
    r.add_argument("--session-file", required=True)
    r.add_argument("--assets-dir", required=True)
    r.add_argument("--year", type=int, required=True)
    r.add_argument("--out-dir", required=True)
    c = sub.add_parser("compare")
    c.add_argument("--out-dir", required=True)
    args = ap.parse_args()
    return run(args) if args.cmd == "run" else compare(args)


if __name__ == "__main__":
    sys.exit(main())
