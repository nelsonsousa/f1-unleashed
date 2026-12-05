#!/bin/sh
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT" || exit 2

OUT=${JS_COVERAGE_DIR:-js-coverage}
PYTHON=${PYTHON:-python3}
THRESHOLD=${JS_PATCH_COVERAGE_MIN:-90}
BASE=${1:-$(git merge-base HEAD dev 2>/dev/null)}

if [ -z "$BASE" ]; then
    echo "js_patch_coverage: no base ref given and no merge base with dev" >&2
    exit 2
fi
if [ ! -f "$OUT/lcov.info" ]; then
    echo "js_patch_coverage: $OUT/lcov.info missing, run scripts/js_coverage.sh first" >&2
    exit 2
fi

SOURCES=$(sed -n 's/.*"sources": *"\([^"]*\)".*/\1/p' "$OUT/coverage-baseline.json" 2>/dev/null | head -n 1)
echo "js_patch_coverage: base $BASE, threshold $THRESHOLD, coverage sources: ${SOURCES:-unknown}"
exec "$PYTHON" -m diff_cover.diff_cover_tool "$OUT/lcov.info" --compare-branch="$BASE" --include 'static/js/**' --fail-under="$THRESHOLD"
