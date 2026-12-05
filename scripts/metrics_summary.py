import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import client_metrics as cm

METRICS = (
    ("longTasks.maxMs", "long task max ms", cm.P95_LONG_TASK_MAX_MS),
    ("frames.maxMs", "frame max ms", cm.P95_FRAME_MAX_MS),
    ("seek.maxMs", "seek max ms", cm.P95_SEEK_MAX_MS),
    ("bus.maxQueueAgeMs", "queue age max ms", cm.P95_QUEUE_AGE_MAX_MS),
    ("flush.maxMs", "flush max ms", None),
    ("bus.maxHandlerMs", "handler max ms", None),
    ("inputDelay.maxMs", "input delay max ms", None),
)
WORST_COUNT = 5


def pick(record, dotted):
    cur = record
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur if isinstance(cur, (int, float)) and not isinstance(cur, bool) else None


def percentile(values, q):
    ordered = sorted(values)
    rank = max(1, math.ceil(q * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def score(record):
    best = 0.0
    for dotted, _, limit in METRICS:
        value = pick(record, dotted)
        if limit and value is not None:
            best = max(best, value / limit)
    return best


def load_windows(directory, days, today):
    cutoff = today - timedelta(days=days)
    windows, skipped = [], 0
    if not directory.is_dir():
        return windows, skipped
    for path in sorted(directory.iterdir()):
        m = cm.FILE_RE.match(path.name)
        if not m or not path.is_file():
            continue
        if datetime.strptime(m.group(1), "%Y-%m-%d").date() <= cutoff:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                skipped += 1
                continue
            if isinstance(rec, dict):
                rec["_day"] = m.group(1)
                windows.append(rec)
            else:
                skipped += 1
    return windows, skipped


def main(argv=None):
    parser = argparse.ArgumentParser(description="Summarise client performance beacon records.")
    parser.add_argument("--days", type=int, default=cm.SUMMARY_DEFAULT_DAYS)
    parser.add_argument("--instance", default=None)
    args = parser.parse_args(argv)

    from app import settings as settings_store
    directory = Path(settings_store.DATA_HOME) / cm.METRICS_DIR_NAME
    today = datetime.now(timezone.utc).date()
    windows, skipped = load_windows(directory, args.days, today)
    if args.instance is not None:
        windows = [w for w in windows if w.get("instance") == args.instance]

    print(f"data home metrics: {directory}")
    print(f"windows: {len(windows)} over the last {args.days} days (skipped lines: {skipped})")
    if not windows:
        print("no windows found")
        return 0

    exceeded = []
    for instance in sorted({str(w.get("instance", "unknown")) for w in windows}):
        group = [w for w in windows if str(w.get("instance", "unknown")) == instance]
        days = sorted({w["_day"] for w in group})
        breaches = sum(1 for w in group if w.get("breach") is True)
        print()
        print(f"instance {instance}: {len(group)} windows, days {days[0]} to {days[-1]} ({len(days)} with data)")
        print(f"breach windows: {breaches} of {len(group)}")
        print(f"{'metric':<22}{'n':>7}{'p50':>10}{'p95':>10}{'max':>10}{'p95 limit':>11}")
        for dotted, label, limit in METRICS:
            values = [v for v in (pick(w, dotted) for w in group) if v is not None]
            if not values:
                print(f"{label:<22}{0:>7}{'-':>10}{'-':>10}{'-':>10}{(limit if limit else '-'):>11}")
                continue
            p95 = percentile(values, 0.95)
            flag = ""
            if limit and p95 > limit:
                flag = "  EXCEEDED"
                exceeded.append((instance, label, p95, limit))
            print(f"{label:<22}{len(values):>7}{percentile(values, 0.5):>10g}{p95:>10g}{max(values):>10g}"
                  f"{(limit if limit else '-'):>11}{flag}")
        print(f"worst {WORST_COUNT} windows (score = largest metric as a multiple of its limit):")
        for w in sorted(group, key=score, reverse=True)[:WORST_COUNT]:
            print(f"  pageId {w.get('pageId', '?')}  day {w['_day']}  score {score(w):.2f}  "
                  f"page {w.get('page', '?')}  mode {w.get('mode', '?')}")

    print()
    if exceeded:
        for instance, label, p95, limit in exceeded:
            print(f"EXCEEDED: instance {instance}, {label}, p95 {p95:g} over {limit}")
        return 1
    print("all p95 values within limits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
