import argparse
import json
import os
import sys
from pathlib import Path

from .build import build
from .kernel import load

STATS_PREFIX = "projection-"


def _print_stats(directory):
    root = Path(directory) if directory else Path(os.environ.get("F1UNLEASHED_DATA_HOME", "")) / "metrics"
    files = sorted(root.glob(f"{STATS_PREFIX}*.jsonl")) if root.is_dir() else []
    if not files:
        print(f"no projection stats files in {root}", file=sys.stderr)
        return 1
    last = {}
    for f in files:
        for line in f.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            last[(row.get("pid"), row.get("backend"))] = row
    for (_, _), row in sorted(last.items(), key=lambda kv: kv[1].get("ts", "")):
        extra = f" cache_hits={row['cache_hits']} cache_misses={row['cache_misses']}" if "cache_hits" in row else ""
        print(f"{row.get('ts')} pid={row.get('pid')} backend={row['backend']}{' final' if row.get('final') else ''} "
              f"calls={row['calls']} cpu~{row['cpu_s']:.2f}s mean={row['mean_us']:.1f}us max={row['max_us']:.0f}us "
              f"process_cpu={row['process_cpu_s']:.1f}s share={row['share'] * 100:.1f}%{extra}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m app.processing.projection_kernel")
    ap.add_argument("--out")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--stats", nargs="?", const="", metavar="METRICS_DIR")
    args = ap.parse_args(argv)
    if args.stats is not None:
        return _print_stats(args.stats)
    path = build(args.out, args.force)
    print(f"built {path}")
    if args.check:
        load(path, refresh=True)
        print("loaded and self-tested")
    return 0


if __name__ == "__main__":
    sys.exit(main())
