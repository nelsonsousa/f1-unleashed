import json
import re
import subprocess
import unittest

from tests import _b815_support as b


def run_node_suite():
    files = sorted(p for p in (b.ROOT / "tests").glob("*.mjs") if not p.name.startswith("test_815B_red_"))
    result = subprocess.run(["node", "--test", "--test-reporter=tap", *map(str, files)], cwd=b.ROOT,
                            capture_output=True, text=True, timeout=300)
    names = set()
    for m in re.finditer(r"^not ok \d+ - (.*)$", result.stdout, re.M):
        name = m.group(1).strip()
        if name.endswith(".mjs"):
            name = "tests/" + name.rsplit("/", 1)[-1]
        names.add(name)
    totals = dict(re.findall(r"^# (tests|pass|fail) (\d+)$", result.stdout, re.M))
    return names, totals


class PinnedKnownRedNodeTests(unittest.TestCase):
    def test_the_failing_node_tests_are_exactly_the_pinned_set_outside_the_phase_b_red_files(self):
        pinned = set(json.loads((b.FIXTURES / "known_red_node.json").read_text(encoding="utf-8")))
        names, totals = run_node_suite()
        self.assertEqual(len(pinned), 0)
        self.assertEqual(sorted(names - pinned), [], "new node failures")
        self.assertEqual(sorted(pinned - names), [], "pinned tests that no longer fail (unexpected pass or rename)")
        self.assertEqual(int(totals["fail"]), 0)


if __name__ == "__main__":
    unittest.main()
