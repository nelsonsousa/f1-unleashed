import argparse
import asyncio
import json
import logging
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from projection_ab import stage_session, _cpu, _rss_mb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session-file", required=True)
    ap.add_argument("--assets-dir", required=True)
    ap.add_argument("--year", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    sys.path.insert(0, str(REPO))
    home = Path(os.environ["F1UNLEASHED_DATA_HOME"])
    session_dir = stage_session(home, Path(args.session_file), Path(args.assets_dir), args.year)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(out / "app.log")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)

    from app.processing import preprocessor
    from app.processing.database import transient_db_path
    from app.processing.file_reader import load_session_info_from_live_jsonl, parse_scheduled_start_utc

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

    db_path = transient_db_path(session_dir)
    rows = status = None
    if db_path.exists():
        con = sqlite3.connect(str(db_path))
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        rows = con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        got = con.execute("SELECT value FROM processing_meta WHERE key='status'").fetchone()
        status = got[0] if got else None
        con.close()
        shutil.copy2(db_path, out / "session.sqlite")

    report = {
        "session_file": str(args.session_file),
        "wall_s": wall,
        "cpu_user_s": cpu1[0] - cpu0[0],
        "cpu_sys_s": cpu1[1] - cpu0[1],
        "cpu_total_s": sum(cpu1[:2]) - sum(cpu0[:2]),
        "maxrss_mb": _rss_mb(),
        "loadavg_start": [round(v, 2) for v in load_start],
        "loadavg_end": [round(v, 2) for v in os.getloadavg()],
        "cpu_count": os.cpu_count(),
        "rows": rows,
        "db_status": status,
        "failed": failed,
        "python": sys.version.split()[0],
        "platform": sys.platform,
    }
    (out / "run.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report))
    return 1 if failed or status != "complete" else 0


if __name__ == "__main__":
    sys.exit(main())
