import atexit
import os
import shutil
import tempfile

os.environ["F1UNLEASHED_ALLOWED_HOSTS"] = "testserver"
os.environ.setdefault("APP_PROJECTION", "numpy")
os.environ.setdefault("APP_PROJECTION_STATS", "0")

_TEST_TMP = tempfile.mkdtemp(prefix="f1u-tests-")
atexit.register(shutil.rmtree, _TEST_TMP, True)
os.environ["TMPDIR"] = _TEST_TMP
tempfile.tempdir = None
