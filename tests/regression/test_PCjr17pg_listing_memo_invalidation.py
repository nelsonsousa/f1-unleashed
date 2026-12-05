import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from app.services.livetiming_fetcher import LiveTimingFetcher


def _si(meeting):
    return {"Key": 1, "Type": "Practice", "Name": "Practice 1",
            "Meeting": {"Name": meeting, "Location": "Sepang"}}


def _write(live, meeting):
    live.write_text(json.dumps({"Type": "SessionInfo", "DateTime": "2026-07-18T10:00:00.000Z",
                                "Json": _si(meeting)}) + "\n")


def _fetcher(cache):
    f = LiveTimingFetcher.__new__(LiveTimingFetcher)
    f.cache_dir = cache
    return f


class ListingMemoInvalidation(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp()) / "cache"
        self.event = self.cache / "2026" / "16_Sepang"
        self.dir = self.event / "Practice1"
        self.dir.mkdir(parents=True)
        self.live = self.dir / "live.jsonl"
        _write(self.live, "Malaysian Grand Prix")
        self.f = _fetcher(self.cache)

    def _meetings(self):
        return {s["session"]: s["meeting"] for s in self.f.get_cached_sessions()}

    def test_rewritten_live_jsonl_with_different_size_is_reread(self):
        self.assertEqual(self._meetings(), {"Practice1": "Malaysian Grand Prix"})
        _write(self.live, "Malaysian Grand Prix Revised")
        self.assertEqual(self._meetings(), {"Practice1": "Malaysian Grand Prix Revised"})

    def test_rewritten_live_jsonl_with_same_size_and_new_mtime_is_reread(self):
        self.assertEqual(self._meetings(), {"Practice1": "Malaysian Grand Prix"})
        before = self.live.stat()
        _write(self.live, "Malaysian Grand Priy")
        os.utime(self.live, ns=(before.st_atime_ns, before.st_mtime_ns + 5_000_000_000))
        self.assertEqual(self.live.stat().st_size, before.st_size)
        self.assertEqual(self._meetings(), {"Practice1": "Malaysian Grand Priy"})

    def test_unchanged_live_jsonl_is_read_once(self):
        import app.services.livetiming_fetcher as mod
        calls = []
        real = mod.load_session_info_from_live_jsonl
        mod.load_session_info_from_live_jsonl = lambda p: (calls.append(p), real(p))[1]
        try:
            self._meetings()
            self._meetings()
        finally:
            mod.load_session_info_from_live_jsonl = real
        self.assertEqual(len(calls), 1)

    def test_entries_for_deleted_sessions_are_dropped_from_the_memo(self):
        self._meetings()
        self.assertIn(self.live, self.f._live_session_info_cache)
        shutil.rmtree(self.dir)
        self.assertEqual(self._meetings(), {})
        self.assertNotIn(self.live, self.f._live_session_info_cache)
