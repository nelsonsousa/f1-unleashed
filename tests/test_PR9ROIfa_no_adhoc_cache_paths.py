"""Pr9 roifa no adhoc cache paths."""
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
ALLOWED = {"app/config.py", "app/services/event_key_service.py"}
PATTERN = re.compile(
    r"\bCACHE_DIR\s*/|\bCACHE_DIR\)\s*/|\b(?:Path|join)\(\s*CACHE_DIR\s*,"
    r"|\bCACHE_DIR\.(?:iterdir|glob|rglob)\("
    r"|\bself\._?cache_dir\s*/|\bself\._?cache_dir\.(?:iterdir|glob|rglob|resolve)\("
)


class NoAdHocCachePathsTest(unittest.TestCase):
    def test_no_module_builds_cache_paths_outside_central_module(self):
        offenders = []
        for py in sorted(APP.rglob("*.py")):
            rel = py.relative_to(APP.parent).as_posix()
            if rel in ALLOWED:
                continue
            for n, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
                if line.lstrip().startswith("#"):
                    continue
                if PATTERN.search(line):
                    offenders.append(f"{rel}:{n}: {line.strip()}")
        self.assertEqual(offenders, [], "ad hoc cache path construction:\n" + "\n".join(offenders))


if __name__ == "__main__":
    unittest.main()
