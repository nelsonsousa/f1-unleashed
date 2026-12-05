"""Build audio segments."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.session import SessionEngine


class BuildAudioSegmentsTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name)
        self.engine = SessionEngine(self.path, "s")

    def _seg(self, name, start_utc=None):
        (self.path / name).write_bytes(b"x")
        if start_utc is not None:
            info = ("audio_info.json" if name == "commentary.aac"
                    else f"audio_info.{name.split('.')[1]}.json")
            (self.path / info).write_text(json.dumps({"start_utc": start_utc}))

    def _run(self, durations):
        def fake_run(cmd, **kw):
            name = Path(cmd[-1]).name
            d = durations[name]
            if isinstance(d, Exception):
                raise d
            return mock.Mock(stdout=f"{d}\n")
        with mock.patch("subprocess.run", side_effect=fake_run):
            return self.engine._build_audio_segments()

    def test_no_audio_files_returns_empty_list(self):
        self.assertEqual(self._run({}), [])

    def test_single_current_segment_uses_audio_info_start_and_probed_duration(self):
        self._seg("commentary.aac", "2026-10-04T13:00:00Z")
        self.assertEqual(self._run({"commentary.aac": 12.5}),
                         [{"start_utc": "2026-10-04T13:00:00Z", "duration": 12.5}])

    def test_rotated_segments_precede_current_in_numeric_order(self):
        self._seg("commentary.002.aac", "2026-10-04T13:20:00Z")
        self._seg("commentary.001.aac", "2026-10-04T13:10:00Z")
        self._seg("commentary.aac", "2026-10-04T13:30:00Z")
        out = self._run({"commentary.001.aac": 100, "commentary.002.aac": 200,
                         "commentary.aac": 300})
        self.assertEqual([s["start_utc"] for s in out],
                         ["2026-10-04T13:10:00Z", "2026-10-04T13:20:00Z",
                          "2026-10-04T13:30:00Z"])
        self.assertEqual([s["duration"] for s in out], [100.0, 200.0, 300.0])

    def test_rotated_segment_reads_its_own_numbered_info_file(self):
        self._seg("commentary.001.aac", "2026-10-04T13:10:00Z")
        self._seg("commentary.aac", "2026-10-04T13:30:00Z")
        out = self._run({"commentary.001.aac": 1, "commentary.aac": 1})
        self.assertEqual(out[0]["start_utc"], "2026-10-04T13:10:00Z")
        self.assertEqual(out[1]["start_utc"], "2026-10-04T13:30:00Z")

    def test_missing_info_file_gives_none_start(self):
        self._seg("commentary.aac")
        self.assertEqual(self._run({"commentary.aac": 5}),
                         [{"start_utc": None, "duration": 5.0}])

    def test_corrupt_info_file_gives_none_start(self):
        self._seg("commentary.aac")
        (self.path / "audio_info.json").write_text("{not json")
        self.assertIsNone(self._run({"commentary.aac": 5})[0]["start_utc"])

    def test_ffprobe_missing_gives_zero_duration(self):
        self._seg("commentary.aac", "2026-10-04T13:00:00Z")
        out = self._run({"commentary.aac": FileNotFoundError()})
        self.assertEqual(out[0]["duration"], 0.0)

    def test_ffprobe_timeout_gives_zero_duration(self):
        self._seg("commentary.aac", "2026-10-04T13:00:00Z")
        out = self._run({"commentary.aac": subprocess.TimeoutExpired("ffprobe", 10)})
        self.assertEqual(out[0]["duration"], 0.0)

    def test_ffprobe_empty_output_gives_zero_duration(self):
        self._seg("commentary.aac", "2026-10-04T13:00:00Z")
        self.assertEqual(self._run({"commentary.aac": ""})[0]["duration"], 0.0)

    def test_ffprobe_garbage_output_gives_zero_duration(self):
        self._seg("commentary.aac", "2026-10-04T13:00:00Z")
        self.assertEqual(self._run({"commentary.aac": "N/A"})[0]["duration"], 0.0)


if __name__ == "__main__":
    unittest.main()
