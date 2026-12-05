# Tests

Skeleton test layout, inherited by every project. Fill in once the tech stack
is chosen (workflow phase 3), then wire the runners into `.github/workflows/ci.yml`.

- `unit/` — fast, isolated, no I/O. Run on every push. One component under test.
- `integration/` — cross-component / real dependencies. Run in the `test` branch.

Both suites run in CI. Locally, run them in the `test` branch only (per the
git workflow in CLAUDE.md).

## Running

```bash
python -m unittest discover -s tests -t . -p "test_*.py"   # Python
node --test tests/*.mjs                                    # frontend
```

**Keep the `-t .`.** It makes `tests` import as a package, so `tests/__init__.py`
runs first and points `F1UNLEASHED_DATA_HOME` at a throwaway tempdir. Without it, unittest
imports the test modules top-level, the fixture never runs, and the DB-building
tests leave scratch `.db` files in the real data home (card 6a63bea1). pytest
picks the package up on its own.

## JavaScript tests and coverage

One-time setup: `npm ci` (installs `c8`, the only dev dependency; `node_modules/` is gitignored).

```bash
npm run test:node          # node --test tests/*.mjs
npm run coverage:node      # node tests under c8, reports in js-coverage/
```

**Loading shipped code in a test.** Use `loadFile` from `tests/helpers/load_file.mjs`, not
`new Function` or `eval` on file text. It compiles the real `static/js` file with its real
`file://` URL as the script name, so V8 coverage is attributed to that file with the right
line numbers. Names the browser would provide are passed as the second argument and become
the file's free variables; top-level functions, `const` and `let` of the file come back as
accessors on the returned object (not for IIFE-wrapped files, which are driven through
their message-bus handlers and `F1Unleashed` exports). `tests/helpers/home_context.mjs` does the
same for `home.js`.

Shipped scripts read the bus, the session config, the colours, the trimmed settings and the
cross-module functions from `window.F1Unleashed`, so a component harness should load through
`loadComponent` in `tests/helpers/f1_globals.mjs`. It takes the same globals map as `loadFile`
(`messageBus`, `SESSION_CONFIG`, `TEAM_COLORS`, `DEFAULT_CAR_COLOR`, `F1_SETTINGS`,
`escapeHtml`, `seekToOffset` become members of the namespace; an `F1Unleashed` object in the
map is merged on top), exposes the namespace both as the free variable `F1Unleashed` and as
`window.F1Unleashed`, and keeps the harness shape in one place.

**Combined coverage (node plus real-browser tests)**:

```bash
PYTHON=venv/bin/python scripts/js_coverage.sh
```

`PYTHON` must be an interpreter that has `pytest` and `playwright` (default `python3`); the
`venv/bin/python` path assumes you run from the repository root with the project venv. Run
`npm ci` first: the script uses `node_modules/.bin/c8` and exits 2 with a message if it is
missing, instead of fetching c8 from the network.

It runs the Playwright test files with the opt-in plugin `tests/jscov_plugin.py` (active only
when `F1_JS_COV_DIR` is set, and only when loaded with `-p jscov_plugin`, so normal pytest runs
and CI are unaffected), then the node tests under c8 in the same temp directory, and writes
`lcov.info`, `cobertura-coverage.xml`, `coverage-summary.json` and `coverage-baseline.json` to
`js-coverage/` (gitignored). The browser test list is derived: every `tests/**/test_*.py` that
imports `playwright`, so a new browser test is picked up without editing the script. A browser
page that crashes cannot wedge the run: the plugin gives up on a coverage dump after 5 s
(`F1_JS_COV_TIMEOUT`) and never changes a test outcome.

The label on the final line is `sources: node+browser` only when browser coverage dump files
were produced and merged, otherwise `sources: node`. That happens if Chromium or playwright is
missing, no browser test is found, or any browser test fails or skips (the browser data is then
discarded). The browser tests skip under a `TMPDIR` longer than about 100 characters; the script
runs them with a short `TMPDIR` under `/tmp` (override with `JS_COVERAGE_SHORT_TMP`). Temporary
data lives in a uniquely named `.jscov-tmp.*` directory inside the output directory, created
and removed by the script itself (parallel runs do not collide; nothing else in
`JS_COVERAGE_DIR` is ever deleted). `JS_COVERAGE_DIR` may be relative (to the repository root)
or absolute.

**Final line and exit status.** The last line is
`js_coverage: sources: <label>, node tests pass N fail M (exit K), reports in <dir>`.
Some node tests fail by design on the current baseline, so node test failures alone do not
make the script fail: it exits 0. It exits non-zero only for tooling errors (c8 not
installed, no coverage report produced: exit 2), when `JS_COVERAGE_BASELINE` is set and lines
coverage decreased (exit 1), or when `JS_COVERAGE_STRICT=1` and the node tests failed (exit
with the node test status). Other knobs: `JS_COVERAGE_DIR`, `JS_COVERAGE_BROWSER=0|1|auto`.

**Patch coverage** of the changed JS lines against a base ref, failing under 90%:

```bash
PYTHON=venv/bin/python scripts/js_patch_coverage.sh [BASE_REF]
```

Without `BASE_REF` it uses the merge base with a local `dev` branch, so a checkout without a
local `dev` branch must pass an explicit base ref. It reads `js-coverage/lcov.info` from a
previous `scripts/js_coverage.sh` run and prints which `sources` that data came from, since a
`node` run covers less than a `node+browser` run.

**Coverage gate.** Patch coverage must be at least 90% on the changed lines, and project
coverage must not decrease against the baseline taken before the change. Gate on lines, not
on V8 branches.

**Project baseline.** `js-coverage/coverage-baseline.json` has `js.lines_pct` (the c8
`total.lines.pct`, over all of `static/js`), counts, `sources` and the commit. Keep the
baseline of a task alongside the task's notes rather than in the repository. To check that
coverage did not decrease, run
`JS_COVERAGE_BASELINE=<path>/coverage-baseline.json scripts/js_coverage.sh`:
it compares `lines_pct` to one decimal and exits 1 on a decrease. Compare like with like:
a `node` baseline against a `node+browser` run is flagged.

V8 branch figures are lenient and lines are physical lines (blank lines inside executed
functions count).
