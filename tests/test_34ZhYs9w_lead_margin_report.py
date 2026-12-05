import importlib.util
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "audio_lead_margin.py"
spec = importlib.util.spec_from_file_location("audio_lead_margin", SCRIPT)
alm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alm)

T = datetime(2026, 8, 21, 10, 30, 0, tzinfo=timezone.utc)


class Pure(unittest.TestCase):
    def test_margin_is_programme_onset_minus_start_minus_ten_minutes(self):
        anchor = datetime(2026, 8, 21, 10, 19, 50, tzinfo=timezone.utc)
        self.assertEqual(alm.margin_s(anchor, 206.0, T), 196.0)

    def test_margin_negative_when_programme_precedes_the_lead(self):
        anchor = datetime(2026, 8, 21, 10, 15, 0, tzinfo=timezone.utc)
        self.assertEqual(alm.margin_s(anchor, 0.0, T), -300.0)

    def test_leading_silence_parse(self):
        log = "silence_start: 0\nsilence_end: 250.5 | silence_duration: 250.5\n"
        self.assertEqual(alm.leading_silence_s(log), 250.5)

    def test_no_silence_means_zero(self):
        self.assertEqual(alm.leading_silence_s(""), 0.0)
        self.assertEqual(alm.leading_silence_s("silence_start: 30\nsilence_end: 40\n"), 0.0)

    def test_silence_to_end_of_probe_is_unknown(self):
        self.assertIsNone(alm.leading_silence_s("silence_start: 0\n"))


class Tree(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def make(self, rel, files, cdn_lines=None):
        d = self.root / "audio" / rel
        d.mkdir(parents=True)
        for name, content in files.items():
            (d / name).write_text(content)
        if cdn_lines is not None:
            c = self.root / "cdn" / rel
            c.mkdir(parents=True)
            (c / "live.jsonl").write_text("\n".join(cdn_lines) + "\n")
        return d

    def test_first_capture_prefers_lowest_numbered_non_empty(self):
        d = self.make("2026/E/Race", {"commentary.002.aac": "x", "commentary.001.aac": "x",
                                      "commentary.000.aac": "", "commentary.aac": "x"})
        path, info = alm.first_capture(d)
        self.assertEqual((path.name, info.name), ("commentary.001.aac", "audio_info.001.json"))

    def test_first_capture_falls_back_to_commentary_aac(self):
        d = self.make("2026/E/Race", {"commentary.aac": "x"})
        path, info = alm.first_capture(d)
        self.assertEqual((path.name, info.name), ("commentary.aac", "audio_info.json"))

    def test_first_capture_none_when_empty(self):
        d = self.make("2026/E/Race", {"commentary.aac": ""})
        self.assertEqual(alm.first_capture(d), (None, None))

    def test_scheduled_start_from_session_info(self):
        info = {"Type": "SessionInfo", "Json": {"StartDate": "2026-08-21T11:30:00",
                                                  "GmtOffset": "01:00:00"}}
        self.make("2026/E/Race", {}, ["not json", json.dumps({"Type": "Other"}), json.dumps(info)])
        got = alm.scheduled_start(self.root / "cdn" / "2026/E/Race")
        self.assertEqual(got, T)

    def test_scheduled_start_none_without_log_or_info(self):
        self.assertIsNone(alm.scheduled_start(self.root / "cdn" / "nothing"))
        self.make("2026/E/Race", {}, [json.dumps({"Type": "Other"})])
        self.assertIsNone(alm.scheduled_start(self.root / "cdn" / "2026/E/Race"))

    def test_report_rows_and_skips(self):
        info = {"Type": "SessionInfo", "Json": {"StartDate": "2026-08-21T10:30:00",
                                                  "GmtOffset": "00:00:00"}}
        self.make("2026/E/Race", {"commentary.aac": "x",
                                  "audio_info.json": json.dumps({"start_utc": "2026-08-21T10:19:50Z"})},
                  [json.dumps(info)])
        self.make("2026/E/Sprint", {"commentary.aac": "x",
                                    "audio_info.json": json.dumps({"start_utc": "2026-08-21T10:19:50"})},
                  [json.dumps(info)])
        self.make("2026/E/Practice1", {"commentary.aac": ""})
        self.make("2026/E/Practice2", {"commentary.aac": "x", "audio_info.json": "{}"})
        self.make("2026/E/Practice3", {"commentary.aac": "x",
                                       "audio_info.json": json.dumps({"start_utc": "2026-08-21T10:19:50.5"})})
        with mock.patch.object(alm, "probe_silence", return_value=206.0):
            rows = alm.report(self.root)
        self.assertEqual(rows, [
            {"session": "2026/E/Race", "leading_silence_s": 206.0, "margin_s": 196.0},
            {"session": "2026/E/Sprint", "leading_silence_s": 206.0, "margin_s": 196.0}])
        with mock.patch.object(alm, "probe_silence", return_value=None):
            self.assertEqual(alm.report(self.root)[0]["margin_s"], None)
        with mock.patch.object(alm, "probe_silence", return_value=206.0):
            self.assertEqual(alm.report(self.root, limit=0), [])
            self.assertEqual(len(alm.report(self.root, limit=1)), 1)

    def test_main_skips_cleanly_without_archive(self):
        with mock.patch.object(alm, "ARCHIVE", self.root / "missing"):
            self.assertEqual(alm.main(), 0)

    def test_main_prints_rows_and_summary(self):
        rows = [{"session": "a", "leading_silence_s": 1.0, "margin_s": 5.0},
                {"session": "b", "leading_silence_s": None, "margin_s": None}]
        (self.root / "audio").mkdir()
        with mock.patch.object(alm, "ARCHIVE", self.root), \
                mock.patch.object(alm, "report", return_value=rows), \
                mock.patch("builtins.print") as pr:
            self.assertEqual(alm.main(), 0)
        self.assertIn("smallest_margin_s=5.0", pr.call_args_list[-1].args[0])

    def test_main_with_no_measurements_prints_only_rows(self):
        (self.root / "audio").mkdir()
        with mock.patch.object(alm, "ARCHIVE", self.root), \
                mock.patch.object(alm, "report", return_value=[]), \
                mock.patch("builtins.print") as pr:
            self.assertEqual(alm.main(), 0)
        pr.assert_not_called()


class AsScript(unittest.TestCase):
    def test_running_as_a_script_exits_zero_when_the_archive_is_missing(self):
        import runpy
        with mock.patch("pathlib.Path.is_dir", return_value=False), \
                self.assertRaises(SystemExit) as cm:
            runpy.run_path(str(SCRIPT), run_name="__main__")
        self.assertEqual(cm.exception.code, 0)


@unittest.skipUnless(Path("/workspace/data/archive/audio").is_dir(), "archive not present")
class RealArchive(unittest.TestCase):
    def test_one_real_session_reports_a_margin(self):
        rows = alm.report(limit=1)
        self.assertEqual(len(rows), 1)
        self.assertIsNotNone(rows[0]["margin_s"])


if __name__ == "__main__":
    unittest.main()
