import json
import os
import subprocess
import sys
import tempfile
import unittest

from tests._batch_support import BATCH_DIR
import compare
from feeds import ics_server

FIXTURES = os.path.join(BATCH_DIR, "fixtures")
ICS_DIR = os.path.join(FIXTURES, "ics")
MODES = ("valid", "empty", "garbage", "error500", "unreachable")


def curl(url):
    return subprocess.run(["curl", "-sS", "-L", "--fail", "--max-time", "10", url],
                          capture_output=True)


class ServerTests(unittest.TestCase):
    def test_valid_serves_fixture_bytes(self):
        with ics_server.IcsServer(ICS_DIR) as s:
            r = curl(ics_server.url_for("valid", s.port, ics_server.free_port()))
        self.assertEqual(r.returncode, 0)
        with open(os.path.join(ICS_DIR, "valid.ics"), "rb") as f:
            self.assertEqual(r.stdout, f.read())
        self.assertEqual(r.stdout.count(b"BEGIN:VEVENT"), 5)

    def test_empty_has_no_events(self):
        with ics_server.IcsServer(ICS_DIR) as s:
            r = curl(ics_server.url_for("empty", s.port, ics_server.free_port()))
        self.assertEqual(r.returncode, 0)
        self.assertNotIn(b"VEVENT", r.stdout)
        self.assertIn(b"BEGIN:VCALENDAR", r.stdout)

    def test_garbage_is_http_200_non_ics(self):
        with ics_server.IcsServer(ICS_DIR) as s:
            r = curl(ics_server.url_for("garbage", s.port, ics_server.free_port()))
        self.assertEqual(r.returncode, 0)
        self.assertNotIn(b"VCALENDAR", r.stdout)

    def test_error500_makes_curl_exit_22(self):
        with ics_server.IcsServer(ICS_DIR) as s:
            r = curl(ics_server.url_for("error500", s.port, ics_server.free_port()))
        self.assertEqual(r.returncode, 22)

    def test_unreachable_makes_curl_exit_7(self):
        with ics_server.IcsServer(ICS_DIR) as s:
            r = curl(ics_server.url_for("unreachable", s.port, ics_server.free_port()))
        self.assertEqual(r.returncode, 7)

    def test_unknown_path_is_404_and_unknown_mode_raises(self):
        with ics_server.IcsServer(ICS_DIR) as s:
            r = curl("http://127.0.0.1:%d/nope" % s.port)
        self.assertEqual(r.returncode, 22)
        with self.assertRaises(ValueError):
            ics_server.url_for("bogus", 1, 2)

    def test_server_binds_loopback_only(self):
        with ics_server.IcsServer(ICS_DIR) as s:
            self.assertEqual(s.httpd.server_address[0], "127.0.0.1")

    def test_free_port_is_not_listening(self):
        port = ics_server.free_port()
        self.assertEqual(curl("http://127.0.0.1:%d/" % port).returncode, 7)


def _app_importable():
    try:
        import icalendar
        return True
    except ImportError:
        return False


@unittest.skipUnless(_app_importable(), "app dependencies not installed in this interpreter")
class DriverTests(unittest.TestCase):
    def _run(self, scenario):
        tmp = tempfile.mkdtemp(prefix="b972-")
        path = os.path.join(tmp, "scenario.json")
        with open(path, "w") as f:
            json.dump(scenario, f)
        tree = BATCH_DIR.rsplit(os.sep + "docker", 1)[0]
        r = subprocess.run([sys.executable, os.path.join(BATCH_DIR, "feeds", "scenario_ics.py"),
                            "--tree", tree, "--scenario", path, "--fixtures", FIXTURES,
                            "--data-home", os.path.join(tmp, "home")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_every_checked_in_mode_matches_its_expectation(self):
        for mode in MODES:
            with open(os.path.join(BATCH_DIR, "scenarios", "ics_" + mode, "scenario.json")) as f:
                scenario = json.load(f)
            self.assertEqual(scenario["ics_mode"], mode)
            diffs = compare.compare(scenario["expect"], self._run(scenario), scenario["normalisers"])
            self.assertEqual(diffs, [], "%s: %s" % (mode, compare.format_diffs(diffs)))

    def test_mode_is_the_only_switch(self):
        modes = {}
        for mode in MODES:
            with open(os.path.join(BATCH_DIR, "scenarios", "ics_" + mode, "scenario.json")) as f:
                s = json.load(f)
            s.pop("expect")
            s.pop("normalisers")
            modes[mode] = s
        self.assertEqual({tuple(sorted(k for k in s if k != "ics_mode")) for s in modes.values()},
                         {("kind", "year")})


if __name__ == "__main__":
    unittest.main()
