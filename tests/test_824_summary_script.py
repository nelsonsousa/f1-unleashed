import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

from tests._824_support import valid_record

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "metrics_summary.py"


def healthy(i=0, **over):
    rec = valid_record(pageId=f"pg-h{i:03d}", instance="inst-a")
    rec["longTasks"] = {"count": 2, "totalMs": 120, "maxMs": 70, "over100": 0, "over250": 0}
    rec["frames"] = {"count": 3600, "maxMs": 30, "buckets": [3590, 10, 0, 0, 0]}
    rec["bus"] = {"messages": 3000, "maxHandlerMs": 4, "maxQueueAgeMs": 20, "buckets": [3000, 0, 0, 0, 0]}
    rec["seek"] = {"count": 1, "maxMs": 400, "lastMs": 400}
    rec["flush"]["maxMs"] = 8
    rec.update(over)
    return rec


EXTREMES = {
    "long task": lambda r: r.update(longTasks={"count": 30, "totalMs": 60000, "maxMs": 5000, "over100": 30, "over250": 30}),
    "frame time": lambda r: r.update(frames={"count": 3600, "maxMs": 900, "buckets": [0, 0, 0, 0, 3600]}),
    "seek latency": lambda r: r.update(seek={"count": 5, "maxMs": 90000, "lastMs": 90000}),
    "queue age": lambda r: r.update(bus={"messages": 3000, "maxHandlerMs": 4, "maxQueueAgeMs": 90000, "buckets": [3000, 0, 0, 0, 0]}),
}


def write_day(home, days_ago, records):
    d = date.today() - timedelta(days=days_ago)
    p = Path(home) / "metrics" / f"client-{d.isoformat()}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as fh:
        for r in records:
            fh.write(json.dumps(r) + "\n")
    return p


def run(home, *args):
    env = dict(os.environ)
    env["F1UNLEASHED_DATA_HOME"] = str(home)
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, timeout=180)


def assert_ran(p):
    assert SCRIPT.exists(), f"{SCRIPT} does not exist"
    assert "Traceback" not in p.stderr, p.stderr
    out = p.stdout.lower()
    assert "p50" in out and "p95" in out and "max" in out, p.stdout


def test_healthy_windows_exit_zero_and_print_p50_p95_max_and_breach_count(tmp_path):
    write_day(tmp_path, 0, [healthy(i) for i in range(30)])
    p = run(tmp_path)
    assert_ran(p)
    assert p.returncode == 0, (p.returncode, p.stdout, p.stderr)
    assert "breach" in p.stdout.lower()


@pytest.mark.parametrize("name", sorted(EXTREMES))
def test_a_threshold_exceeded_exits_non_zero(tmp_path, name):
    recs = []
    for i in range(30):
        r = healthy(i)
        EXTREMES[name](r)
        recs.append(r)
    write_day(tmp_path, 0, recs)
    p = run(tmp_path)
    assert_ran(p)
    assert p.returncode != 0, p.stdout


def test_a_missing_metrics_directory_and_a_missing_data_home_exit_zero_without_a_traceback(tmp_path):
    p = run(tmp_path)
    assert SCRIPT.exists(), f"{SCRIPT} does not exist"
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert "Traceback" not in p.stderr
    p2 = run(tmp_path / "does-not-exist")
    assert p2.returncode == 0, (p2.stdout, p2.stderr)
    assert "Traceback" not in p2.stderr


def test_an_empty_metrics_directory_and_empty_files_exit_zero(tmp_path):
    (tmp_path / "metrics").mkdir()
    p = run(tmp_path)
    assert SCRIPT.exists(), f"{SCRIPT} does not exist"
    assert p.returncode == 0, (p.stdout, p.stderr)
    write_day(tmp_path, 0, [])
    p = run(tmp_path)
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert "Traceback" not in p.stderr


def test_the_breach_window_count_is_reported(tmp_path):
    recs = [healthy(i, breach=(i < 7)) for i in range(20)]
    write_day(tmp_path, 0, recs)
    p = run(tmp_path)
    assert_ran(p)
    lines = [ln for ln in p.stdout.splitlines() if "breach" in ln.lower()]
    assert any("7" in ln.replace("20", "") for ln in lines), p.stdout


def test_the_five_worst_windows_are_listed_and_the_others_are_not(tmp_path):
    recs = []
    for i in range(1, 9):
        r = healthy(i)
        r["pageId"] = f"pg-w{i}"
        r["longTasks"]["maxMs"] = 60 + i
        r["frames"]["maxMs"] = 20 + i
        r["seek"]["maxMs"] = 100 + i
        r["bus"]["maxQueueAgeMs"] = 10 + i
        recs.append(r)
    write_day(tmp_path, 0, recs)
    p = run(tmp_path)
    assert_ran(p)
    for i in range(4, 9):
        assert f"pg-w{i}" in p.stdout, (i, p.stdout)
    for i in range(1, 4):
        assert f"pg-w{i}" not in p.stdout, (i, p.stdout)


def test_days_option_excludes_older_files(tmp_path):
    bad = []
    for i in range(30):
        r = healthy(i)
        EXTREMES["long task"](r)
        bad.append(r)
    write_day(tmp_path, 30, bad)
    write_day(tmp_path, 0, [healthy(i) for i in range(30)])
    recent = run(tmp_path, "--days", "7")
    assert_ran(recent)
    assert recent.returncode == 0, recent.stdout
    wide = run(tmp_path, "--days", "60")
    assert_ran(wide)
    assert wide.returncode != 0, wide.stdout


def test_instance_option_selects_one_instance(tmp_path):
    a = []
    for i in range(30):
        r = healthy(i, instance="inst-a")
        EXTREMES["frame time"](r)
        a.append(r)
    b = [healthy(100 + i, instance="inst-b") for i in range(30)]
    write_day(tmp_path, 0, a + b)
    only_b = run(tmp_path, "--instance", "inst-b")
    assert_ran(only_b)
    assert only_b.returncode == 0, only_b.stdout
    only_a = run(tmp_path, "--instance", "inst-a")
    assert_ran(only_a)
    assert only_a.returncode != 0, only_a.stdout


def test_records_are_read_across_several_day_files(tmp_path):
    for d in range(3):
        write_day(tmp_path, d, [healthy(d * 100 + i) for i in range(10)])
    extreme = []
    for i in range(30):
        r = healthy(500 + i)
        EXTREMES["seek latency"](r)
        extreme.append(r)
    write_day(tmp_path, 1, extreme)
    p = run(tmp_path)
    assert_ran(p)
    assert p.returncode != 0
