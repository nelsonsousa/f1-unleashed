import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

NEEDS_SYSTEM_LIB = {
    "cairosvg": "libcairo2",
    "cairocffi": "libcairo2",
}

REVIEWED_NO_SYSTEM_LIB = {
    "fastapi", "uvicorn", "jinja2", "pydantic", "aiohttp", "signalrcore",
    "websockets", "requests", "pyjwt", "pywebview", "markdown", "numpy",
    "pandas", "pillow", "httpx", "pdfminer.six", "scipy", "icalendar",
    "contourpy", "starlette", "anyio", "shapely", "pytest", "pytest-cov",
    "diff-cover", "ruff", "mypy", "cffi", "ziglang",
}


def requirement_names():
    names = set()
    for fname in ("requirements.txt", "requirements-dev.txt"):
        for line in (ROOT / fname).read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            m = re.match(r"[A-Za-z0-9_.\-]+", line)
            if m:
                names.add(m.group(0).lower().replace("_", "-"))
    return names


def apt_packages(dockerfile="batch.Dockerfile"):
    text = (ROOT / "docker" / dockerfile).read_text()
    text = text.replace("\\\n", " ")
    pkgs = set()
    for line in text.splitlines():
        if "apt-get install" in line:
            tail = line.split("apt-get install", 1)[1]
            tail = re.split(r"&&|;", tail)[0]
            pkgs.update(t for t in tail.split() if not t.startswith("-"))
    return pkgs


class BatchImageNativeDepsTests(unittest.TestCase):
    def test_apt_line_is_found(self):
        self.assertIn("git", apt_packages())

    def test_each_python_package_needing_a_system_lib_has_its_apt_package(self):
        pkgs = apt_packages()
        present = requirement_names()
        for name, apt in NEEDS_SYSTEM_LIB.items():
            if name in present:
                self.assertIn(apt, pkgs, f"{name} needs {apt} in docker/batch.Dockerfile apt-get install")

    def test_test_images_install_ffmpeg(self):
        for dockerfile in ("batch.Dockerfile", "pytest.Dockerfile"):
            self.assertIn("ffmpeg", apt_packages(dockerfile), dockerfile)

    def test_cairosvg_is_pinned_so_the_check_is_live(self):
        self.assertIn("cairosvg", requirement_names())

    def test_apt_install_keeps_no_install_recommends(self):
        text = (ROOT / "docker" / "batch.Dockerfile").read_text()
        self.assertIn("--no-install-recommends", text)

    def test_every_requirement_has_been_reviewed_for_native_libs(self):
        unreviewed = requirement_names() - REVIEWED_NO_SYSTEM_LIB - set(NEEDS_SYSTEM_LIB)
        self.assertEqual(unreviewed, set(), "new requirement: decide if it needs an apt library")


if __name__ == "__main__":
    unittest.main()
