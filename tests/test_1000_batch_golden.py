import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest

from tests._batch_support import BATCH_DIR
import compare

FIXTURES = os.path.join(BATCH_DIR, "fixtures")
SCENARIO = os.path.join(BATCH_DIR, "scenarios", "golden_mini", "scenario.json")
TREE = os.path.dirname(os.path.dirname(BATCH_DIR))


def _app_importable():
    try:
        import icalendar
        return True
    except ImportError:
        return False


@unittest.skipUnless(_app_importable(), "app dependencies not installed in this interpreter")
class GoldenScenarioTests(unittest.TestCase):
    def _load(self):
        with open(SCENARIO) as f:
            return json.load(f)

    def _run(self, scenario, **env):
        tmp = tempfile.mkdtemp(prefix="b1000-")
        path = os.path.join(tmp, "scenario.json")
        with open(path, "w") as f:
            json.dump(scenario, f)
        r = subprocess.run([sys.executable, os.path.join(BATCH_DIR, "feeds", "scenario_live.py"),
                            "--tree", TREE, "--scenario", path, "--fixtures", FIXTURES,
                            "--data-home", os.path.join(tmp, "home")],
                           capture_output=True, text=True, env=dict(os.environ, **env))
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_processed_messages_match_the_stored_golden(self):
        scenario = self._load()
        self.assertTrue(scenario["expect"]["messages"])
        actual = self._run(scenario, TZ="Pacific/Auckland", PYTHONHASHSEED="12345")
        diffs = compare.compare(scenario["expect"], actual, scenario.get("normalisers"))
        self.assertEqual(diffs, [], compare.format_diffs(diffs))

    def test_one_changed_message_is_reported(self):
        scenario = self._load()
        expect = copy.deepcopy(scenario["expect"])
        expect["messages"][0][0] += 1
        diffs = compare.compare(expect, self._run(scenario), scenario.get("normalisers"))
        self.assertEqual([d[0] for d in diffs], ["messages[0][0]"])


if __name__ == "__main__":
    unittest.main()
