import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

C8_STUB = r"""#!/bin/sh
for arg in "$@"; do
    case "$arg" in
        --temp-directory=*) TMPD=${arg#--temp-directory=} ;;
        --reports-dir=*) REPORTS=${arg#--reports-dir=} ;;
    esac
done
echo "# tests 4"; echo "# pass 3"; echo "# fail 1"
[ "${STUB_C8_NOREPORT:-0}" = 1 ] && exit 1
n=$(find "$TMPD" -maxdepth 1 -name 'coverage-pw-*.json' | wc -l | tr -d ' ')
if [ "$n" -gt 0 ]; then pct=50; else pct=30; fi
mkdir -p "$REPORTS"
printf '{"total":{"lines":{"pct":%s,"covered":%s,"total":100},"functions":{"pct":1},"branches":{"pct":1}}}' "$pct" "$pct" > "$REPORTS/coverage-summary.json"
echo "SF:x" > "$REPORTS/lcov.info"
echo "Coverage summary"
echo "Lines : $pct%"
exit "${STUB_NODE_STATUS:-0}"
"""

PYTHON_STUB = r"""#!/bin/sh
if [ "$1" = "-m" ]; then
    echo "$@" > "$STUB_ARGS"
    [ "${STUB_DUMP:-0}" = 1 ] && echo '{"result":[]}' > "$F1_JS_COV_DIR/coverage-pw-1-0.json"
    echo "3 passed in 0.1s"
    exit "${STUB_BROWSER_STATUS:-0}"
fi
exit 0
"""


def write_exe(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class JsCoverageScriptTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="jscovroot."))
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "scripts").mkdir()
        for name in ("js_coverage.sh", "js_patch_coverage.sh"):
            shutil.copy(REPO / "scripts" / name, self.root / "scripts" / name)
        write_exe(self.root / "node_modules/.bin/c8", C8_STUB)
        write_exe(self.root / "stub_python", PYTHON_STUB)
        (self.root / "tests/unit").mkdir(parents=True)
        (self.root / "tests/unit/test_pw_b.py").write_text("from playwright.sync_api import sync_playwright\n")
        (self.root / "tests/unit/test_pw_a.py").write_text("import playwright\n")
        (self.root / "tests/unit/test_plain.py").write_text("import unittest\n")
        self.args_file = self.root / "pytest-args.txt"

    def run_script(self, script="js_coverage.sh", args=(), **env):
        full = dict(os.environ, PYTHON=str(self.root / "stub_python"), STUB_ARGS=str(self.args_file),
                    JS_COVERAGE_BROWSER="1", JS_COVERAGE_SHORT_TMP=str(self.root))
        for key in ("JS_COVERAGE_DIR", "JS_COVERAGE_STRICT", "JS_COVERAGE_BASELINE"):
            full.pop(key, None)
        full.update(env)
        return subprocess.run(["sh", str(self.root / "scripts" / script), *args], env=full, cwd=self.root,
                              capture_output=True, text=True, timeout=60)

    def final_line(self, result):
        return result.stdout.strip().splitlines()[-1]

    def baseline(self, out_dir):
        return json.loads(Path(out_dir, "coverage-baseline.json").read_text())["js"]

    def test_absolute_output_dir_with_dumps_labels_node_plus_browser_and_merges(self):
        out = self.root / "abs-out"
        result = self.run_script(JS_COVERAGE_DIR=str(out), STUB_DUMP="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("sources: node+browser", self.final_line(result))
        self.assertEqual(self.baseline(out)["lines_pct"], 50)
        self.assertEqual(self.baseline(out)["sources"], "node+browser")

    def test_relative_output_dir_with_dumps_labels_node_plus_browser_and_merges(self):
        result = self.run_script(JS_COVERAGE_DIR="rel-out", STUB_DUMP="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("sources: node+browser", self.final_line(result))
        self.assertEqual(self.baseline(self.root / "rel-out")["lines_pct"], 50)

    def test_no_dump_files_labels_node_only_for_absolute_and_relative_dir(self):
        for out in (str(self.root / "abs-none"), "rel-none"):
            result = self.run_script(JS_COVERAGE_DIR=out, STUB_DUMP="0")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("sources: node,", self.final_line(result))
            self.assertNotIn("node+browser", result.stdout)
            self.assertEqual(self.baseline(self.root / out)["lines_pct"], 30)

    def test_failed_browser_tests_discard_dumps_and_label_node(self):
        result = self.run_script(JS_COVERAGE_DIR="out", STUB_DUMP="1", STUB_BROWSER_STATUS="1")
        self.assertIn("sources: node,", self.final_line(result))
        self.assertEqual(self.baseline(self.root / "out")["lines_pct"], 30)

    def test_final_line_reports_node_counts_and_exit_is_zero_when_node_tests_fail(self):
        result = self.run_script(JS_COVERAGE_DIR="out", STUB_NODE_STATUS="1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("node tests pass 3 fail 1 (exit 1)", self.final_line(result))

    def test_strict_mode_exits_with_node_status(self):
        result = self.run_script(JS_COVERAGE_DIR="out", STUB_NODE_STATUS="1", JS_COVERAGE_STRICT="1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_missing_report_is_a_tooling_error(self):
        result = self.run_script(JS_COVERAGE_DIR="out", STUB_C8_NOREPORT="1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)

    def test_unrelated_tmp_under_user_dir_survives_and_no_temp_left_behind(self):
        out = self.root / "userdir"
        (out / "tmp").mkdir(parents=True)
        (out / "tmp" / "keep.txt").write_text("mine")
        self.run_script(JS_COVERAGE_DIR=str(out), STUB_DUMP="1")
        self.assertEqual((out / "tmp" / "keep.txt").read_text(), "mine")
        self.assertEqual([p.name for p in out.glob(".jscov-tmp.*")], [])

    def test_temp_dir_removed_when_c8_fails(self):
        out = self.root / "userdir"
        self.run_script(JS_COVERAGE_DIR=str(out), STUB_C8_NOREPORT="1")
        self.assertEqual([p.name for p in out.glob(".jscov-tmp.*")], [])

    def test_missing_c8_fails_with_npm_ci_message_and_never_fetches(self):
        (self.root / "node_modules/.bin/c8").unlink()
        fake_bin = self.root / "bin"
        write_exe(fake_bin / "npx", "#!/bin/sh\ntouch \"$STUB_ARGS.npx\"\nexit 0\n")
        result = self.run_script(JS_COVERAGE_DIR="out", PATH=f"{fake_bin}:{os.environ['PATH']}")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("npm ci", result.stdout)
        self.assertFalse(Path(str(self.args_file) + ".npx").exists())

    def test_browser_test_list_is_derived_from_playwright_imports(self):
        self.run_script(JS_COVERAGE_DIR="out", STUB_DUMP="1")
        args = self.args_file.read_text()
        self.assertIn("tests/unit/test_pw_a.py", args)
        self.assertIn("tests/unit/test_pw_b.py", args)
        self.assertNotIn("test_plain", args)

    def test_patch_script_prints_sources_of_the_coverage_it_read(self):
        self.run_script(JS_COVERAGE_DIR="out", STUB_DUMP="0")
        result = self.run_script("js_patch_coverage.sh", args=("HEAD",), JS_COVERAGE_DIR="out")
        self.assertIn("coverage sources: node", result.stdout)


if __name__ == "__main__":
    unittest.main()
