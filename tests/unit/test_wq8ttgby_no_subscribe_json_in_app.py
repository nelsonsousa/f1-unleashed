import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"
NAMES = re.compile(
    r"subscribe\.json|load_subscribe_json|_initial_state|_subscribe_data|_subscribe_captured"
)


class NoSubscribeJsonReferencesRemainInApp(unittest.TestCase):
    def test_no_app_source_mentions_subscribe_json_or_its_plumbing(self):
        hits = []
        for path in sorted(p for p in APP.rglob("*.py") if not p.name.startswith("._")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if NAMES.search(line):
                    hits.append(f"{path.relative_to(APP.parent)}:{n}: {line.strip()}")
        self.assertEqual(hits, [], "subscribe.json plumbing still present:\n" + "\n".join(hits))

    def test_session_engine_has_no_dead_gmt_offset_or_initial_state_attributes(self):
        src = (APP / "processing" / "session.py").read_text(encoding="utf-8")
        self.assertNotIn("self._initial_state", src)
        self.assertNotIn("self._gmt_offset", src)


if __name__ == "__main__":
    unittest.main()
