#!/usr/bin/env bash
# Profiled pre-process of Silverstone SprintQualifying then Sprint, one run each, strictly one after the other.
#
# Run:   bash scripts/profile_silverstone.sh
# Dry:   env DRY=1 bash scripts/profile_silverstone.sh
#
# Environment overrides
#   EVENT_DIR  event folder holding <Session>/replay.jsonl or live.jsonl plus trackMetadata.json and trackMap.svg
#              default: <repo>/../../data/archive/cache/2026/Silverstone_2026-07-05
#   VENV       default: <repo>/../../data/profile-venv ; created with requirements.txt installed on the first run
#   PYTHON     interpreter to use instead of the venv
#   OUT_ROOT   default: <repo>/../../data/profile-runs ; results go to OUT_ROOT/<UTC timestamp>/<Session>/
#   SESSIONS   default: "SprintQualifying Sprint"
#   PROCESSOR_STATS  1 turns on the per-handler CPU timings (processors-*.jsonl); default 0 keeps them out of the measurement
#
# Per session in OUT_ROOT/<timestamp>/<Session>/
#   run.json                 wall, CPU, load average, rows, status
#   session.sqlite           the session database
#   processors-*.jsonl      per-handler CPU timings (only with PROCESSOR_STATS=1)
#   session-profile-*.json   the profile (phases, threads, sampled stacks, I/O and pressure counters)
#   analysis/                end of session analysis files
#   app.log                  app log including the profile summary
# Summary: OUT_ROOT/<timestamp>/SUMMARY.txt
# The C projection kernel is built first and APP_PROJECTION=c makes a missing library an error, not a numpy fallback.
# Each run uses a fresh data home. PROCESSOR_STATS=1 turns the per-handler profiler on (it adds overhead); the default keeps it out of the measurement.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")"
EVENT_DIR="${EVENT_DIR:-$REPO/../../data/archive/cache/2026/Silverstone_2026-07-05}"
OUT_ROOT="${OUT_ROOT:-$REPO/../../data/profile-runs}"
SESSIONS="${SESSIONS:-SprintQualifying Sprint}"
VENV="${VENV:-$REPO/../../data/profile-venv}"
if [ -z "${PYTHON:-}" ]; then PYTHON="$VENV/bin/python"; fi
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$OUT_ROOT/$STAMP"
YEAR="$(basename "$(dirname "$EVENT_DIR")")"

echo "repo:    $REPO ($(git -C "$REPO" rev-parse --short HEAD) $(git -C "$REPO" branch --show-current))"
echo "python:  $PYTHON"
echo "event:   $EVENT_DIR (year $YEAR)"
echo "out:     $OUT"
fail=0
if [ ! -x "$PYTHON" ] && [ "$PYTHON" = "$VENV/bin/python" ]; then
    echo "creating $VENV and installing requirements (first run only)"
    python3 -m venv "$VENV" && "$PYTHON" -m pip install -q -r "$REPO/requirements.txt" || { echo "venv setup failed"; exit 2; }
fi
if ! imp="$(cd "$REPO" && "$PYTHON" -c "import app.processing.preprocessor, app.processing.session_profile" 2>&1)"; then
    echo "PREFLIGHT FAIL: the app does not import with $PYTHON:"; echo "$imp" | tail -3
    echo "Fix: $PYTHON -m pip install -r $REPO/requirements.txt   (or delete $VENV and rerun to rebuild it)"
    fail=1
fi
if [ "$fail" = 0 ]; then
    "$PYTHON" -m pip install -q -r "$REPO/requirements-build.txt" \
        && (cd "$REPO" && "$PYTHON" -m app.processing.projection_kernel --force --check) \
        || { echo "PREFLIGHT FAIL: the C projection kernel did not build"; fail=1; }
fi
for s in $SESSIONS; do
    f="$EVENT_DIR/$s/live.jsonl"; [ -f "$f" ] || f="$EVENT_DIR/$s/replay.jsonl"
    [ -f "$f" ] || { echo "PREFLIGHT FAIL: no live.jsonl or replay.jsonl in $EVENT_DIR/$s"; fail=1; }
done
[ -f "$EVENT_DIR/trackMetadata.json" ] || { echo "PREFLIGHT FAIL: no trackMetadata.json in $EVENT_DIR"; fail=1; }
[ "$fail" = 0 ] || exit 2
[ "${DRY:-0}" = 1 ] && { echo "DRY: preflight ok, nothing run"; exit 0; }

mkdir -p "$OUT"
: > "$OUT/SUMMARY.txt"
for s in $SESSIONS; do
    f="$EVENT_DIR/$s/live.jsonl"; [ -f "$f" ] || f="$EVENT_DIR/$s/replay.jsonl"
    home="$(mktemp -d "${TMPDIR:-/tmp}/f1u-profile-XXXXXX")"
    echo "== $s: start $(date -u +%H:%M:%S) load $(uptime | sed 's/.*load average[s]*: //')"
    env F1UNLEASHED_DATA_HOME="$home" APP_SESSION_PROFILE=1 APP_PROCESSOR_STATS="${PROCESSOR_STATS:-0}" APP_PROJECTION=c PYTHONHASHSEED=0 \
        "$PYTHON" "$HERE/profile_session.py" --session-file "$f" --assets-dir "$EVENT_DIR" --year "$YEAR" \
        --out-dir "$OUT/$s" > "$OUT/$s.stdout" 2> "$OUT/$s.stderr"
    rc=$?
    cp "$home"/metrics/session-profile-*.json "$home"/metrics/processors-*.jsonl "$OUT/$s/" 2>/dev/null
    [ -d "$home/analysis" ] && cp -R "$home/analysis" "$OUT/$s/analysis"
    rm -rf "$home"
    echo "$s rc=$rc $(tail -c 300 "$OUT/$s.stdout" | tr '\n' ' ')" | tee -a "$OUT/SUMMARY.txt"
done
echo "done: $OUT"
