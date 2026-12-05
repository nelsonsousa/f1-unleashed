import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEST = '''
import pytest


@pytest.mark.real_data
def test_needs_the_archive():
    pass


def test_plain():
    pass
'''


class RealDataMarkerOptIn(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        shutil.copy(ROOT / "conftest.py", self.dir / "conftest.py")
        (self.dir / "test_sample.py").write_text(TEST)

    def run_pytest(self, *args):
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rs", "--rootdir",
             str(self.dir), *args],
            cwd=self.dir, capture_output=True, text=True, timeout=120)
        return proc.returncode, proc.stdout + proc.stderr

    def test_default_run_skips_real_data_tests_and_says_how_to_opt_in(self):
        code, out = self.run_pytest("--strict-markers")
        self.assertEqual(code, 0, out)
        self.assertIn("1 passed, 1 skipped", out)
        self.assertIn("opt in with -m real_data", out)

    def test_naming_the_marker_runs_the_real_data_test(self):
        code, out = self.run_pytest("--strict-markers", "-m", "real_data")
        self.assertEqual(code, 0, out)
        self.assertIn("1 passed", out)
        self.assertNotIn("skipped", out)

    def test_an_unrelated_marker_expression_still_skips_it(self):
        code, out = self.run_pytest("--strict-markers", "-m", "not slow")
        self.assertIn("1 passed, 1 skipped", out)
