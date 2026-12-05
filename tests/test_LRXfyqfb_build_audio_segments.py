import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.session import SessionEngine


class SegmentMapPlacementTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name)
        self.engine = SessionEngine(self.path, "s")
        self.probes = []

    def _seg(self, name, start_utc=None, info_text=None, size=1):
        (self.path / name).write_bytes(b"x" * size)
        info = ("audio_info.json" if name == "commentary.aac"
                else f"audio_info.{name.split('.')[1]}.json")
        if info_text is not None:
            (self.path / info).write_text(info_text)
        elif start_utc is not None:
            (self.path / info).write_text(json.dumps({"start_utc": start_utc}))

    def _run(self, durations):
        def fake_run(cmd, **kw):
            name = Path(cmd[-1]).name
            self.probes.append(name)
            return mock.Mock(stdout=f"{durations[name]}\n")
        with mock.patch("subprocess.run", side_effect=fake_run):
            return self.engine._build_audio_segments()

    def test_each_segment_carries_its_own_pdt_anchor_not_a_shared_one(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self._seg("commentary.002.aac", "2026-10-04T13:02:10Z")
        self._seg("commentary.aac", "2026-10-04T13:05:00Z")
        out = self._run({"commentary.001.aac": 100, "commentary.002.aac": 100,
                         "commentary.aac": 30})
        self.assertEqual(out, [
            {"start_utc": "2026-10-04T13:00:00Z", "duration": 100.0},
            {"start_utc": "2026-10-04T13:02:10Z", "duration": 100.0},
            {"start_utc": "2026-10-04T13:05:00Z", "duration": 30.0},
        ])

    def test_rotation_gap_is_preserved_as_anchor_spacing_larger_than_duration(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self._seg("commentary.aac", "2026-10-04T13:02:10Z")
        out = self._run({"commentary.001.aac": 100, "commentary.aac": 30})
        self.assertEqual(out[0]["duration"], 100.0)
        self.assertEqual(out[1]["start_utc"], "2026-10-04T13:02:10Z")

    def test_overlapping_segments_are_not_trimmed_or_merged(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self._seg("commentary.aac", "2026-10-04T13:01:30Z")
        out = self._run({"commentary.001.aac": 100, "commentary.aac": 50})
        self.assertEqual(out, [
            {"start_utc": "2026-10-04T13:00:00Z", "duration": 100.0},
            {"start_utc": "2026-10-04T13:01:30Z", "duration": 50.0},
        ])

    def test_segments_are_returned_in_file_order_not_anchor_order(self):
        self._seg("commentary.001.aac", "2026-10-04T13:10:00Z")
        self._seg("commentary.002.aac", "2026-10-04T13:00:00Z")
        out = self._run({"commentary.001.aac": 5, "commentary.002.aac": 5})
        self.assertEqual([s["start_utc"] for s in out],
                         ["2026-10-04T13:10:00Z", "2026-10-04T13:00:00Z"])

    def test_only_three_digit_rotation_names_are_included(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self._seg("commentary.01.aac", "2026-10-04T13:01:00Z")
        self._seg("commentary.1000.aac", "2026-10-04T13:02:00Z")
        self._seg("commentary.abc.aac", "2026-10-04T13:03:00Z")
        out = self._run({"commentary.001.aac": 5})
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["start_utc"], "2026-10-04T13:00:00Z")

    def test_rotated_segment_with_missing_own_info_does_not_borrow_current_anchor(self):
        self._seg("commentary.001.aac")
        self._seg("commentary.aac", "2026-10-04T13:30:00Z")
        out = self._run({"commentary.001.aac": 10, "commentary.aac": 10})
        self.assertIsNone(out[0]["start_utc"])
        self.assertEqual(out[1]["start_utc"], "2026-10-04T13:30:00Z")

    def test_segment_without_usable_start_is_kept_with_none_not_dropped(self):
        self._seg("commentary.001.aac")
        self._seg("commentary.002.aac", "2026-10-04T13:00:00Z")
        out = self._run({"commentary.001.aac": 10, "commentary.002.aac": 10})
        self.assertEqual(len(out), 2)
        self.assertIsNone(out[0]["start_utc"])

    def test_all_segments_without_start_are_all_returned_with_none(self):
        self._seg("commentary.001.aac")
        self._seg("commentary.aac")
        out = self._run({"commentary.001.aac": 10, "commentary.aac": 10})
        self.assertEqual([s["start_utc"] for s in out], [None, None])

    def test_info_without_start_utc_key_gives_none_start(self):
        self._seg("commentary.aac", info_text=json.dumps({"file": "a.aac"}))
        self.assertIsNone(self._run({"commentary.aac": 5})[0]["start_utc"])

    def test_info_with_null_start_utc_gives_none_start(self):
        self._seg("commentary.aac", info_text=json.dumps({"start_utc": None}))
        self.assertIsNone(self._run({"commentary.aac": 5})[0]["start_utc"])

    def test_rotated_duration_is_probed_once_while_file_is_unchanged(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self._run({"commentary.001.aac": 100})
        self._run({"commentary.001.aac": 999})
        self.assertEqual(self.probes, ["commentary.001.aac"])
        self.assertEqual(self._run({"commentary.001.aac": 999})[0]["duration"], 100.0)

    def test_rotated_duration_is_reprobed_when_file_size_changes(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self._run({"commentary.001.aac": 100})
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z", size=50)
        out = self._run({"commentary.001.aac": 120})
        self.assertEqual(out[0]["duration"], 120.0)
        self.assertEqual(len(self.probes), 2)

    def test_current_segment_duration_is_reprobed_every_call_as_it_grows(self):
        self._seg("commentary.aac", "2026-10-04T13:00:00Z")
        first = self._run({"commentary.aac": 10})
        second = self._run({"commentary.aac": 25})
        self.assertEqual(first[0]["duration"], 10.0)
        self.assertEqual(second[0]["duration"], 25.0)
        self.assertEqual(self.probes, ["commentary.aac", "commentary.aac"])

    def test_zero_duration_probe_is_not_cached_so_it_is_retried(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self.assertEqual(self._run({"commentary.001.aac": 0})[0]["duration"], 0.0)
        self.assertEqual(self._run({"commentary.001.aac": 77})[0]["duration"], 77.0)

    def test_two_rotated_segments_are_cached_independently(self):
        self._seg("commentary.001.aac", "2026-10-04T13:00:00Z")
        self._seg("commentary.002.aac", "2026-10-04T13:05:00Z")
        out = self._run({"commentary.001.aac": 100, "commentary.002.aac": 200})
        again = self._run({"commentary.001.aac": 1, "commentary.002.aac": 2})
        self.assertEqual([s["duration"] for s in out], [100.0, 200.0])
        self.assertEqual([s["duration"] for s in again], [100.0, 200.0])

    def test_output_shape_has_exactly_start_utc_and_duration_keys(self):
        self._seg("commentary.aac", "2026-10-04T13:00:00Z")
        out = self._run({"commentary.aac": 9})
        self.assertEqual(set(out[0]), {"start_utc", "duration"})


if __name__ == "__main__":
    unittest.main()
