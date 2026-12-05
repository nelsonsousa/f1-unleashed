#!/bin/sh
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT" || exit 2

OUT=${JS_COVERAGE_DIR:-js-coverage}
mkdir -p "$OUT" || exit 2
OUT=$(cd "$OUT" && pwd) || exit 2
PYTHON=${PYTHON:-python3}
BROWSER=${JS_COVERAGE_BROWSER:-auto}
BASELINE=${JS_COVERAGE_BASELINE:-}
C8=node_modules/.bin/c8
BROWSER_TESTS=$(grep -rlE '^[[:space:]]*(import|from) playwright' --include='test_*.py' tests 2>/dev/null | sort | tr '\n' ' ')
TEMP=""
SOURCES=node

log() { printf 'js_coverage: %s\n' "$*"; }

cleanup() {
    [ -n "$TEMP" ] && rm -rf -- "$TEMP"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

browser_dump_count() {
    find "$TEMP" -maxdepth 1 -name 'coverage-pw-*.json' | wc -l | tr -d ' '
}

browser_available() {
    [ -x "${CHROMIUM:-/usr/bin/chromium}" ] && "$PYTHON" -c "import playwright" 2>/dev/null
}

run_browser_tests() {
    short_tmp=$(mktemp -d "${JS_COVERAGE_SHORT_TMP:-/tmp}/jscov.XXXXXX") || return 1
    log "running browser tests with V8 coverage (TMPDIR=$short_tmp)"
    TMPDIR=$short_tmp PYTHONDONTWRITEBYTECODE=1 F1_JS_COV_DIR="$TEMP" F1_JS_ROOT="$ROOT" PYTHONPATH="$ROOT/tests" \
        "$PYTHON" -m pytest -p jscov_plugin -p no:cacheprovider -q -rs $BROWSER_TESTS > "$OUT/browser-tests.log" 2>&1
    status=$?
    rm -rf -- "$short_tmp"
    tail -n 3 "$OUT/browser-tests.log"
    [ "$status" -eq 0 ] && ! grep -Eq '^SKIPPED|[0-9]+ (skipped|failed|errors?)' "$OUT/browser-tests.log"
}

collect_browser() {
    case "$BROWSER" in
        0) log "browser coverage disabled (JS_COVERAGE_BROWSER=0)"; return ;;
        auto) browser_available || { log "chromium or playwright missing: node tests only"; return; } ;;
    esac
    if [ -z "$BROWSER_TESTS" ]; then
        log "no browser tests found: node tests only"
        return
    fi
    if run_browser_tests && [ "$(browser_dump_count)" -gt 0 ]; then
        SOURCES=node+browser
    else
        log "WARNING: browser tests failed, skipped or produced no coverage, discarding it: node tests only"
        rm -f -- "$TEMP"/coverage-pw-*.json
    fi
}

run_node_tests() {
    "$C8" --temp-directory="$TEMP" --clean=false --all --src=static/js --include='static/js/**' \
        --reporter=lcov --reporter=cobertura --reporter=json-summary --reporter=text-summary \
        --reports-dir="$OUT" node --test tests/*.mjs > "$OUT/node-tests.log" 2>&1
    NODE_STATUS=$?
    NODE_PASS=$(sed -n 's/^# pass //p' "$OUT/node-tests.log" | tail -n 1)
    NODE_FAIL=$(sed -n 's/^# fail //p' "$OUT/node-tests.log" | tail -n 1)
    sed -n '/Coverage summary/,$p' "$OUT/node-tests.log"
}

write_baseline() {
    SOURCES=$SOURCES COMMIT=$(git rev-parse --short HEAD 2>/dev/null || echo unknown) OUT_FILE="$OUT/coverage-baseline.json" \
    SUMMARY="$OUT/coverage-summary.json" node -e '
const fs = require("fs");
const t = JSON.parse(fs.readFileSync(process.env.SUMMARY, "utf8")).total;
const doc = { js: {
    lines_pct: t.lines.pct, lines_covered: t.lines.covered, lines_total: t.lines.total,
    functions_pct: t.functions.pct, branches_pct: t.branches.pct,
    sources: process.env.SOURCES, base_commit: process.env.COMMIT } };
fs.writeFileSync(process.env.OUT_FILE, JSON.stringify(doc, null, 2) + "\n");
'
}

compare_baseline() {
    [ -n "$BASELINE" ] || return 0
    BASELINE=$BASELINE CURRENT="$OUT/coverage-baseline.json" node -e '
const fs = require("fs");
const read = (p) => JSON.parse(fs.readFileSync(p, "utf8")).js;
const base = read(process.env.BASELINE), cur = read(process.env.CURRENT);
const round = (n) => Math.round(n * 10) / 10;
if (base.sources !== cur.sources) console.log("js_coverage: WARNING sources differ: baseline " + base.sources + ", current " + cur.sources);
const ok = round(cur.lines_pct) >= round(base.lines_pct);
console.log("js_coverage: lines " + round(base.lines_pct) + "% -> " + round(cur.lines_pct) + "% " + (ok ? "OK" : "DECREASED"));
process.exit(ok ? 0 : 1);
'
}

if [ ! -x "$C8" ]; then
    log "c8 is not installed (missing $C8): run 'npm ci' in $ROOT first"
    exit 2
fi
rm -f -- "$OUT/coverage-summary.json" "$OUT/lcov.info"
TEMP=$(mktemp -d "$OUT/.jscov-tmp.XXXXXX") || exit 2

collect_browser
run_node_tests

if [ ! -f "$OUT/coverage-summary.json" ]; then
    log "no coverage report produced, see $OUT/node-tests.log"
    exit 2
fi

write_baseline || { log "could not write coverage-baseline.json"; exit 2; }
compare_baseline
status=$?
[ "${JS_COVERAGE_STRICT:-0}" = 1 ] && [ "$NODE_STATUS" -ne 0 ] && status=$NODE_STATUS
log "sources: $SOURCES, node tests pass ${NODE_PASS:-?} fail ${NODE_FAIL:-?} (exit $NODE_STATUS), reports in $OUT"
exit $status
