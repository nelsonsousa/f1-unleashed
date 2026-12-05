import tempfile
import time
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

from app.services.audio_pdt_tracker import PdtTracker


def _make_tracker():
    tmp = tempfile.mkdtemp()
    t = PdtTracker(master_url="https://example.invalid/hls.m3u8", cache_path=Path(tmp))
    t._start_seq = 100
    return t


class ExtendLedgerWallMs(unittest.TestCase):
    def test_new_entry_carries_wall_ms_close_to_call_time(self):
        t = _make_tracker()
        before_ms = int(time.time() * 1000)
        t._extend_ledger([{"seq": 100, "pdt": datetime.now(timezone.utc),
                            "dur": 2.56, "disc": False}])
        after_ms = int(time.time() * 1000)

        self.assertEqual(len(t._ledger), 1)
        entry = t._ledger[0]
        self.assertIn("wall_ms", entry)
        self.assertGreaterEqual(entry["wall_ms"], before_ms)
        self.assertLessEqual(entry["wall_ms"], after_ms)

    def test_wall_ms_is_per_entry_not_shared_across_calls(self):
        t = _make_tracker()
        clock = mock.Mock(time=mock.Mock(side_effect=[1000.0, 1000.05]))
        with mock.patch("app.services.audio_pdt_tracker.time", clock):
            t._extend_ledger([{"seq": 100, "pdt": datetime.now(timezone.utc),
                                "dur": 2.56, "disc": False}])
            t._extend_ledger([{"seq": 101, "pdt": datetime.now(timezone.utc),
                                "dur": 2.56, "disc": False}])

        self.assertEqual(len(t._ledger), 2)
        self.assertEqual([e["wall_ms"] for e in t._ledger], [1000000, 1000050])

    def test_existing_fields_unchanged(self):
        t = _make_tracker()
        pdt = datetime.now(timezone.utc)
        t._extend_ledger([{"seq": 100, "pdt": pdt, "dur": 2.56, "disc": True}])

        entry = t._ledger[0]
        self.assertEqual(entry["seq"], 100)
        self.assertEqual(entry["dur"], 2.56)
        self.assertTrue(entry["disc"])
        self.assertTrue(entry["pdt"].startswith(pdt.strftime("%Y-%m-%dT%H:%M:%S")))


if __name__ == "__main__":
    unittest.main()
