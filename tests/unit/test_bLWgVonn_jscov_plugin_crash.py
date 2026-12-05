import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")
HARD_TIMEOUT = 45

HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None

INNER = TESTS / "fixtures" / "jscov_crash_inner.py"


@unittest.skipIf(not HAS_PLAYWRIGHT or CHROMIUM is None, "chromium/playwright unavailable")
class JscovPluginCrashTest(unittest.TestCase):
    def run_inner(self, work):
        test_file = Path(work, "test_inner.py")
        shutil.copy(INNER, test_file)
        env = dict(os.environ, TMPDIR=work, F1_JS_COV_DIR=str(Path(work, "dumps")),
                   PYTHONPATH=str(TESTS), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, "-m", "pytest", "-p", "jscov_plugin", "-p", "no:cacheprovider",
                               "-q", str(test_file)], env=env, cwd=work, capture_output=True, text=True,
                              timeout=HARD_TIMEOUT)

    def test_page_close_after_crash_does_not_hang(self):
        work = tempfile.mkdtemp(prefix="jscrash.", dir="/tmp")
        self.addCleanup(shutil.rmtree, work, True)
        try:
            result = self.run_inner(work)
        except subprocess.TimeoutExpired:
            self.fail(f"page.close() hung for {HARD_TIMEOUT}s after a page crash with the coverage plugin on")
        self.assertEqual(result.returncode, 0, result.stdout[-1500:] + result.stderr[-500:])
        self.assertIn("1 passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
