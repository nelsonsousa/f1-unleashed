# Dockerised test environments

Containerised unit + integration testing: the image is built fresh from `requirements.txt` +
`requirements-dev.txt` every time, so "works in the container" means "works from a clean
install," not "works because of whatever state this particular venv happens to be in today."

## Why this exists

This project has repeatedly hit stale-shebang and other host-venv drift issues running the
test suite directly against the development checkout's venv. A container sidesteps
that whole class of problem.

## What's here

```
docker-compose.test.yml        # the whole thing, at the repo root
docker/pytest.Dockerfile       # python unit + integration suite
docker/node-tests.Dockerfile   # node --test tests/*.mjs (frontend unit tests)
```

## Running the unit + integration suite (Python)

```bash
docker compose -f docker-compose.test.yml build pytest
docker compose -f docker-compose.test.yml run --rm pytest
```

This runs the exact same command `.github/workflows/ci.yml`'s `unit-tests` job runs
(`pytest --cov=app --cov-report=term`), against the exact same `requirements.txt` +
`requirements-dev.txt` a fresh clone would install — so a pass here is a real CI-equivalent
pass, not an approximation. It covers `tests/unit/`, `tests/integration/`, `tests/regression/`,
and every top-level `tests/test_*.py` file.

## Running the JS test suite

```bash
docker compose -f docker-compose.test.yml build node-tests
docker compose -f docker-compose.test.yml run --rm node-tests
```

This image only needs `static/js/*.js` and `tests/*.mjs` (the tests read the source directly
and wrap it in `new Function(...)`, per the pattern in `tests/test_settings_schema.mjs`) — no
npm install, no `package.json`, nothing to drift.

## Not covered (and why)

- **Multi-OS matrix.** Not built. Docker's own container OS already gives OS-independence
  from whatever the *host* is running, and this project has no OS-specific code paths the
  test suite exercises differently by host OS.
- **Browser testing.** Not built. This app's frontend has no automated browser test harness
  today; `tests/*.mjs`'s source-extraction-based approach deliberately avoids needing a real
  browser/DOM.
- **End-to-end testing against a live-timing simulator.** Previously built as an `e2e`
  compose profile against a sibling `repos/sim` checkout; removed since that checkout isn't
  part of this project's environment and the profile was never wired into CI.
- **CI integration.** Nothing here touches `.github/workflows/ci.yml`; this harness is a
  local, human-run tool.

## Batch verification image (card 972)

One command that runs the whole suite once against a pinned commit and a baseline, replays
manipulated feeds, and writes a single report, instead of verifying change by change. The image
is purpose built: its ENTRYPOINT is the runner, there is no shell to drive, and everything it
produces lands in one mounted folder (default `/out` inside the container).

```
docker/batch.Dockerfile       python 3.13 + node 22 + git + curl + ffmpeg, non-root, requirements baked in
docker/batch/run.sh           host wrapper (primary entry point)
docker/batch/                 runner, report, gates.json, feeds, fixtures, scenarios, expectations
docker-compose.test.yml       `batch` service (profile `batch`), same thing with the mounts spelled out
```

System libraries: the image apt-installs `libcairo2`, which `cairosvg` (via `cairocffi`) loads at import time; without it every test that imports `app.main` fails at collection with `OSError: no library called "cairo-2" was found`. `tests/test_972_batch_native_deps.py` keeps the apt line in step with `requirements*.txt`. `docker/pytest.Dockerfile` installs it too.

### Run it

```bash
cd /path/to/any/worktree/of/the/repo
docker/batch/run.sh --build --commit 4d0b72b --baseline 6f2db4e --out ./batch-out
```

`--build` builds the image first (tagged `f1unleashed-batch`); leave it out once built. The commit
is a runtime argument, so testing another commit needs no rebuild. The wrapper mounts the repo's
git common directory read-only at `/repo.git` (a worktree's own `.git` file points at a host
path that does not exist in the container) and `--out` at `/out`, runs with `--network none`,
`--cpus 4` and `--memory 6g` (override with `--cpus`, `--memory`), and as your uid/gid so the
output files are yours. The last line it prints is the absolute host path of the output folder,
which you can move into the workspace as a unit.

Compose equivalent:

```bash
BATCH_GIT_DIR="$(git rev-parse --path-format=absolute --git-common-dir)" \
BATCH_COMMIT=4d0b72b BATCH_OUT="$PWD/batch-out" BATCH_UID="$(id -u)" BATCH_GID="$(id -g)" \
docker compose -f docker-compose.test.yml run --rm batch
```

`run.sh` resolves `--commit` and `--baseline` to full SHAs on the host, in the directory it is run from, so `HEAD` means that checkout's HEAD. `--commit=REF` and `--baseline=REF` are resolved the same way; abbreviated option names are rejected. Compose does no resolving and `BATCH_COMMIT` defaults to empty (so the `pytest` and `node-tests` services are unaffected when it is unset): pass a SHA (`$(git rev-parse HEAD)`) for the `batch` service. The runner exits 2 with a message when the commit is empty or is the literal word `HEAD`, because the container only sees the shared git dir, whose HEAD belongs to the main checkout.

### Arguments

| Argument | Meaning |
|---|---|
| `--commit REF` | Commit under test. Resolved to a full SHA first; an unknown ref exits 2 before any test runs. |
| `--baseline REF` | Baseline, default read from `docker/batch/gates.json` (`6f2db4e`). |
| `--no-baseline-run` | Skip the baseline test run and diff failing sets against the stored lists in `docker/batch/expectations/` (about half the CPU). Project-coverage gate is then not measured. |
| `--update-expectations` | Write the baseline's failing sets to `<out>/expectations/` for review; copy them over `docker/batch/expectations/` and commit. |
| `--allow-req-drift` | Run even if the commit's `requirements*.txt` differ from the ones baked into the image. Default is exit 2 with `REQUIREMENTS DRIFT: rebuild the image`. |
| `--skip-scenarios` | Skip feed scenarios. |
| `--cpus N`, `--memory M`, `--out DIR`, `--image NAME` | Wrapper only. |

Exit codes: 0 every measured gate passed; 1 a gate failed (named in the report and on the last
output line); 2 usage or infrastructure error (bad ref, requirements drift, runner crash).
Thresholds live only in `docker/batch/gates.json`.

### Output folder

```
report.md                 the consolidated report (same headings as the manual consolidated run)
coverage-baseline.json    project coverage, delta and per-file percentages
raw/commit/, raw/baseline/   pytest.xml, pytest.out.txt, node.tap, coverage.json per tree
error.txt                 only when the run died
expectations/             only with --update-expectations
```

### How the commit is pinned

Both trees are exported with `git archive` from the mounted git objects, never from a working
tree, so uncommitted or untracked files on the host cannot reach the tested tree. Patch coverage
is diffed SHA to SHA from the same git directory. After the run, every exported file is hashed
against `git ls-tree` and any change is a failed gate (`Tree integrity`).

### Adding a scenario

A scenario is a directory `docker/batch/scenarios/<name>/scenario.json`; rebuild the image to
bake it in.

- live.jsonl: `{"kind": "live", "fixture": "<dir under fixtures/live>", "year": 2026, "cache_key": "01_Testville", "session": "Race", "transforms": [...], "normalisers": {...}, "expect": {...}}`.
  Put the capture at `docker/batch/fixtures/live/<fixture>/live.jsonl` (small, scrubbed, no
  credentials). Transforms, applied in order: `truncate {lines}`, `drop_topic {topic, match_z}`,
  `append_malformed {kind: truncated_json|not_json|nul_byte, trailing_newline}`,
  `corrupt_line {index}`. The file is placed where the app reads it
  (`<data home>/cache/<year>/<cache_key>/<Session>/live.jsonl`, via `event_key_service.session_path`)
  and read with the app's own `file_reader`.
- Golden messages: a `live` scenario with `"process": true` also runs the placed file through the app's
  `SessionPreProcessor` and compares every output row, in write order, as `expect.messages`
  (`[offset_ms, topic, data]`). `scenarios/golden_mini` covers the 12 line `mini` fixture only. When a
  processing change is intended, re-run the driver, review the diff and paste the new output into `expect`.
- ICS calendar: `{"kind": "ics", "ics_mode": "valid|empty|garbage|error500|unreachable", "year": 2026, ...}`.
  A loopback server in the container serves `docker/batch/fixtures/ics/*.ics`; the runner points
  `endpoints.f1CalendarIcsUrl` at it through a one-key `settings.json` and calls
  `calendar_service.refresh_store`. Switching mode is only this field.
- `expect` is the normalised output of a known-good run. `normalisers` supports `drop` (dotted
  paths, `*` wildcard), `sort` and `regex` rules so ports, temp paths and timestamps compare
  equal. Run the same driver by hand (`python docker/batch/feeds/scenario_live.py --help`) to
  produce the first expectation, then review it like any other diff.

### Not covered (and why)

- Browser (playwright based) tests: not exercised in the image.
- A real live session: only recorded captures are replayed.
- `real_data` tests.
- JS coverage (`scripts/js_coverage.sh`): needs c8 and a browser probe, a follow-up.
- Golden comparison on a real capture: only the small synthetic fixture has one, so telemetry, position,
  lap and calibration processors are not covered by it.
- Calendar fault tests from card 973 are not written here; the ICS server and
  `feeds/scenario_ics.py` driver are the hook they can use.
- Building and running the image itself was never done in the container that authored it
  (no Docker there); the first host run is the build verification.
