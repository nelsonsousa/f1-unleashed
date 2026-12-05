import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = ROOT / "docker" / "batch"


class PytestImageDataHomeTests(unittest.TestCase):
    def test_data_home_variable_in_pytest_image_is_the_one_the_app_reads(self):
        text = (ROOT / "docker" / "pytest.Dockerfile").read_text()
        used = set(re.findall(r"F1[A-Z_]*DATA_HOME", text))
        self.assertEqual(used, {"F1UNLEASHED_DATA_HOME"})
        self.assertIn('"F1UNLEASHED_DATA_HOME"', (ROOT / "app" / "settings.py").read_text())


class GatesKeysTests(unittest.TestCase):
    def test_every_gates_json_key_is_read_by_the_runner(self):
        keys = json.loads((BATCH / "gates.json").read_text())
        code = "".join(p.read_text() for p in BATCH.glob("*.py"))
        unread = [k for k in keys if '"%s"' % k not in code]
        self.assertEqual(unread, [])


if __name__ == "__main__":
    unittest.main()
