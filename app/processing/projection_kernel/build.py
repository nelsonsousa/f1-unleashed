import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "proj.c"
LIB_NAME = "libproj.so"
LIB_ENV = "PROJECTION_KERNEL_LIB"


def default_path():
    override = os.environ.get(LIB_ENV)
    return Path(override) if override else HERE / LIB_NAME


def build(dest=None, force=False):
    dest = Path(dest) if dest else default_path()
    if not force and dest.exists() and dest.stat().st_mtime >= SOURCE.stat().st_mtime:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "ziglang", "cc", "-O3", "-ffp-contract=off", "-shared", "-fPIC", "-o",
           str(dest), str(SOURCE), "-lm"]
    subprocess.run(cmd, check=True)
    return dest
