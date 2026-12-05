import tempfile
import unittest
from pathlib import Path

from app.services.livetiming_fetcher import LiveTimingFetcher


def _make_fetcher(cache: Path) -> LiveTimingFetcher:
    f = LiveTimingFetcher.__new__(LiveTimingFetcher)
    f.cache_dir = cache
    return f


class CachedListingSurvivesUnusableLiveJsonl(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp()) / "cache"
        self.good = self.cache / "2026" / "16_Sepang" / "Practice1"
        self.bad = self.cache / "2026" / "16_Sepang" / "Practice3"
        for d in (self.good, self.bad):
            d.mkdir(parents=True)
        (self.good / "live.jsonl").write_text(
            '{"Type":"SessionInfo","Json":{"Type":"Practice","Meeting":{"Name":"Sepang"}}}\n'
        )
        (self.bad / "live.jsonl").write_bytes(b'\xff\xfe not json\n123\n[]\n')
        self.fetcher = _make_fetcher(self.cache)

    def test_listing_does_not_raise_when_a_live_jsonl_has_no_usable_session_info(self):
        sessions = self.fetcher.get_cached_sessions()
        by_name = {s["session"]: s for s in sessions}
        self.assertEqual(set(by_name), {"Practice1", "Practice3"})
        self.assertEqual(by_name["Practice1"]["meeting"], "Sepang")
        self.assertEqual(by_name["Practice3"]["meeting"], "")

    def test_legacy_listing_does_not_raise_when_live_jsonl_is_empty(self):
        legacy = self.cache / "legacy_session"
        legacy.mkdir(parents=True)
        (legacy / "live.jsonl").write_text("")
        info = self.fetcher._build_session_info_legacy(legacy, legacy / "live.jsonl")
        self.assertIn("modified", info)


if __name__ == "__main__":
    unittest.main()
