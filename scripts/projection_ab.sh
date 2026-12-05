#!/usr/bin/env bash
# Projection A/B on one session replay: numpy reference versus the C kernel.
#
# What it does
#   Replays ONE session end to end through the app's own offline build path
#   (SessionPreProcessor.run(force=True), the same call the app makes when it builds a session
#   database after a download, and the same engine the session open path runs; see
#   app/processing/preprocessor.py), first with APP_PROJECTION=numpy, then with
#   APP_PROJECTION=c. One at a time, never in parallel, same session, same machine, same
#   PYTHONHASHSEED. Each run gets its own fresh data home so nothing is shared or reused.
#   Then it compares the two sqlite outputs and writes a report.
#
# Run (fish friendly, nothing fish specific inside):
#   bash scripts/projection_ab.sh
#   env DRY=1 bash scripts/projection_ab.sh                  # preflight and plan only, runs nothing
#   env SESSION_FILE=/path/live.jsonl ASSETS_DIR=/path/event bash scripts/projection_ab.sh
#
# Inputs (host paths differ from the dev container; override with environment variables)
#   SESSION_FILE  the session's live.jsonl
#                 default: <repo>/../../data/archive/cache/2026/Baku_2026-09-26/Qualifying/live.jsonl
#                 (container path /workspace/data/archive/cache/2026/Baku_2026-09-26/Qualifying/live.jsonl)
#   ASSETS_DIR    the event folder holding trackMetadata.json and trackMap.svg; its name is the event
#                 folder name and its parent folder name must be the year
#                 default: <repo>/../../data/dockerData-1988/cache/2026/Baku_2026-09-26
#                 (container path /workspace/data/dockerData-1988/cache/2026/Baku_2026-09-26)
#   YEAR          default: the name of ASSETS_DIR's parent folder
#   PYTHON        interpreter with the app's requirements installed; default <repo>/venv/bin/python
#                 if it exists, else python3. The C build also needs the ziglang package
#                 (pip install -r requirements-build.txt) unless the library is already built.
#   OUT_ROOT      default: <repo>/../../data/c-projection-kernel/ab-runs ; results go to
#                 OUT_ROOT/<UTC timestamp>/
#   DRY=1         print the plan and the preflight result, run nothing
#   MIN_FREE_MB   disk space required in OUT_ROOT, default 3000
#
# Outputs in OUT_ROOT/<timestamp>/
#   session-numpy.sqlite, session-c.sqlite   the two session databases
#   run-numpy.json, run-c.json               wall, CPU (user, sys, children), peak RSS, load, row counts
#   app-numpy.log, app-c.log                 app logs, each has the "projection backend:" line
#   report.md, report.json, topics.csv       comparison (rows per topic, payload equality, differences
#                                            listed with neighbouring rows and per-field values)
#   Exit code 0 only when both runs completed and every row of every topic is identical.
#
# Estimated duration (NOT measured on the app; extrapolated from the DS benchmark of the same
# session at max speed, where numpy took 4 to 10 minutes and C 3 to 4 minutes): about 8 to 25
# minutes in total on a quiet machine (numpy run 5 to 15 minutes, C run 3 to 10 minutes, plus
# the one-off library build of about 10 seconds and the comparison of about 1 minute).
# The first number worth reading is the end-of-session analysis row in the report; it also runs
# the projection and is part of both timings.
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"

SESSION_FILE="${SESSION_FILE:-$REPO/../../data/archive/cache/2026/Baku_2026-09-26/Qualifying/live.jsonl}"
ASSETS_DIR="${ASSETS_DIR:-$REPO/../../data/dockerData-1988/cache/2026/Baku_2026-09-26}"
OUT_ROOT="${OUT_ROOT:-$REPO/../../data/c-projection-kernel/ab-runs}"
MIN_FREE_MB="${MIN_FREE_MB:-3000}"
DRY="${DRY:-0}"

if [ -z "${PYTHON:-}" ]; then
    if [ -x "$REPO/venv/bin/python" ]; then
        PYTHON="$REPO/venv/bin/python"
    else
        PYTHON="python3"
    fi
fi

fail() {
    echo "PREFLIGHT FAILED: $1" >&2
    exit 2
}

ok() {
    echo "ok: $1"
}

if [ -d "$ASSETS_DIR" ]; then
    ASSETS_DIR="$(cd "$ASSETS_DIR" && pwd)"
fi
YEAR="${YEAR:-$(basename "$(dirname "$ASSETS_DIR")")}"

echo "== preflight =="
command -v "$PYTHON" >/dev/null 2>&1 || fail "interpreter '$PYTHON' not found (set PYTHON=/path/to/python)"
ok "python: $("$PYTHON" -c 'import sys; print(sys.executable, sys.version.split()[0])')"

[ -f "$SESSION_FILE" ] || fail "SESSION_FILE not found: $SESSION_FILE (set SESSION_FILE=/path/to/live.jsonl)"
[ -s "$SESSION_FILE" ] || fail "SESSION_FILE is empty: $SESSION_FILE"
ok "session file: $SESSION_FILE ($(wc -c < "$SESSION_FILE" | tr -d ' ') bytes)"

[ -d "$ASSETS_DIR" ] || fail "ASSETS_DIR not found: $ASSETS_DIR (set ASSETS_DIR=/path/to/event/folder)"
[ -f "$ASSETS_DIR/trackMetadata.json" ] || fail "no trackMetadata.json in $ASSETS_DIR"
[ -f "$ASSETS_DIR/trackMap.svg" ] || fail "no trackMap.svg in $ASSETS_DIR"
case "$YEAR" in
    [0-9][0-9][0-9][0-9]) ;;
    *) fail "YEAR '$YEAR' is not a four digit year; ASSETS_DIR's parent folder must be the year, or set YEAR=2026" ;;
esac
ok "assets: $ASSETS_DIR (year $YEAR)"

"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || fail "python 3.11 or newer is required"
(cd "$REPO" && "$PYTHON" -c 'import numpy, cffi; import app.processing.preprocessor' >/dev/null 2>"${TMPDIR:-/tmp}/projection_ab_import.err") \
    || { cat "${TMPDIR:-/tmp}/projection_ab_import.err" >&2; fail "the app or numpy or cffi cannot be imported with $PYTHON (install requirements.txt)"; }
ok "app, numpy and cffi import"

LIB_STATE="present"
if ! (cd "$REPO" && "$PYTHON" -c 'from app.processing import projection_kernel as k; k.load()' >/dev/null 2>&1); then
    LIB_STATE="missing or not loadable, will be built"
    (cd "$REPO" && "$PYTHON" -c 'import ziglang' >/dev/null 2>&1) \
        || fail "the C library is not built and ziglang is not installed: $PYTHON -m pip install -r requirements-build.txt"
fi
ok "C library: $LIB_STATE"

mkdir -p "$OUT_ROOT" 2>/dev/null || fail "cannot create OUT_ROOT $OUT_ROOT"
FREE_MB="$(df -Pk "$OUT_ROOT" | awk 'NR==2 {print int($4/1024)}')"
[ "${FREE_MB:-0}" -ge "$MIN_FREE_MB" ] || fail "only ${FREE_MB:-0} MB free in $OUT_ROOT, need $MIN_FREE_MB (set MIN_FREE_MB or OUT_ROOT)"
ok "disk: $FREE_MB MB free in $OUT_ROOT"

CORES="$("$PYTHON" -c 'import os; print(os.cpu_count() or 1)')"
LOAD="$("$PYTHON" -c 'import os; print(round(os.getloadavg()[0], 2))')"
"$PYTHON" -c "import sys; sys.exit(0 if $LOAD < $CORES / 2.0 else 1)" \
    || echo "warning: 1 minute load average $LOAD on $CORES cores; timings will be noisy, quiet the machine for a fair comparison"

STAMP="$(date -u +%Y%m%d-%H%M%S)"
RUN="$OUT_ROOT/$STAMP"

echo
echo "== plan =="
echo "session file : $SESSION_FILE"
echo "assets dir   : $ASSETS_DIR"
echo "results      : $RUN"
echo "step 1       : build the C library if needed ($LIB_STATE)"
echo "step 2       : replay with APP_PROJECTION=numpy (fresh data home $RUN/home-numpy)"
echo "step 3       : replay with APP_PROJECTION=c     (fresh data home $RUN/home-c)"
echo "step 4       : compare, write $RUN/report.md"
echo "estimate     : 8 to 25 minutes in total (see script header)"

if [ "$DRY" = "1" ]; then
    echo
    echo "DRY=1: nothing was run."
    exit 0
fi

mkdir -p "$RUN" || fail "cannot create $RUN"

if [ "$LIB_STATE" != "present" ]; then
    echo
    echo "== building the C library =="
    (cd "$REPO" && "$PYTHON" -m app.processing.projection_kernel --check) || { echo "ERROR: the C library build failed" >&2; exit 3; }
fi

run_one() {
    impl="$1"
    echo
    echo "== replay with APP_PROJECTION=$impl (started $(date -u +%H:%M:%S) UTC) =="
    mkdir -p "$RUN/home-$impl" "$RUN/tmp-$impl"
    (cd "$REPO" && env PYTHONHASHSEED=0 APP_PROJECTION="$impl" \
        F1UNLEASHED_DATA_HOME="$RUN/home-$impl" TMPDIR="$RUN/tmp-$impl" \
        "$PYTHON" scripts/projection_ab.py run --impl "$impl" --session-file "$SESSION_FILE" \
        --assets-dir "$ASSETS_DIR" --year "$YEAR" --out-dir "$RUN")
    code=$?
    if [ "$code" -ne 0 ]; then
        echo "ERROR: the $impl run failed with exit code $code, see $RUN/app-$impl.log" >&2
        return "$code"
    fi
    rm -rf "$RUN/home-$impl/cache" "$RUN/tmp-$impl"
    return 0
}

run_one numpy || exit 4
run_one c || exit 4

echo
echo "== comparison =="
(cd "$REPO" && "$PYTHON" scripts/projection_ab.py compare --out-dir "$RUN")
CODE=$?
echo
echo "report: $RUN/report.md"
exit "$CODE"
