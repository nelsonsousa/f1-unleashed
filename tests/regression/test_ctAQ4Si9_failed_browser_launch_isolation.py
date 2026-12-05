"""Ct aq4 si9 failed browser launch isolation."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGE_TEST = "tests/integration/test_ctAQ4Si9_missing_session_message_page.py"
ASYNC_TEST = "tests/unit/test_O3LbSB8I_document_catalog.py"


class FailedBrowserLaunchDoesNotPoisonTheProcessTest(unittest.TestCase):
    def test_async_tests_after_a_failed_launch_still_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            long_tmp = Path(tmp, "a" * 90, "b" * 90)
            long_tmp.mkdir(parents=True)
            env = dict(os.environ, CHROMIUM_PATH=str(Path(tmp, "missing-chromium")), TMPDIR=str(long_tmp))
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", PAGE_TEST,
                 f"{ASYNC_TEST}::RunTrackMapBuildTest", f"{ASYNC_TEST}::EnsureTrackMapOnDemandTest",
                 f"{ASYNC_TEST}::BuildableTest"],
                cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
        tail = proc.stdout[-3000:] + proc.stderr[-1000:]
        summary = proc.stdout.strip().splitlines()[-1]
        self.assertEqual(proc.returncode, 0, tail)
        self.assertNotIn("failed", summary, tail)
        self.assertNotIn("error", summary, tail)


if __name__ == "__main__":
    unittest.main()
