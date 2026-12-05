"""Tests."""
import atexit
import os
import shutil
import tempfile

_TEST_DATA_HOME = tempfile.mkdtemp(prefix="f1u-tests-")
os.environ["F1UNLEASHED_DATA_HOME"] = _TEST_DATA_HOME
atexit.register(shutil.rmtree, _TEST_DATA_HOME, ignore_errors=True)
