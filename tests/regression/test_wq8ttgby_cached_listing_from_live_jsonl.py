import os
import json
import tempfile
import unittest
from pathlib import Path

from app.services.livetiming_fetcher import LiveTimingFetcher

MIB = 1024 * 1024
SI = {"Key": 11330, "Type": "Practice", "Name": "Practice 1",
      "Meeting": {"Name": "Malaysian Grand Prix", "Location": "Sepang"}}


def _env(topic, data):
    return json.dumps({"Type": topic, "DateTime": "2026-07-18T10:00:00.000Z", "Json": data})


def _fetcher(cache: Path) -> LiveTimingFetcher:
    f = LiveTimingFetcher.__new__(LiveTimingFetcher)
    f.cache_dir = cache
    return f


def _pad_rows(total_bytes: int) -> list[str]:
    row = _env("TimingData", {"pad": "x" * 900})
    return [row] * (total_bytes // (len(row) + 1) + 1)


class CachedListingReadsLiveJsonl(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp()) / "cache"
        self.sess = self.cache / "2026" / "16_Sepang" / "Practice1"
        self.sess.mkdir(parents=True)
        self.f = _fetcher(self.cache)

    def _write(self, rows, path=None):
        (path or self.sess / "live.jsonl").write_text("\n".join(rows) + "\n")

    def _listing(self):
        return {s["session"]: s for s in self.f.get_cached_sessions()}

    def test_ac6_meeting_and_session_type_come_from_live_jsonl_without_subscribe_json(self):
        self._write([_env("Heartbeat", {}), _env("SessionInfo", SI)])
        info = self._listing()["Practice1"]
        self.assertEqual(info["meeting"], "Malaysian Grand Prix")
        self.assertEqual(info["session_type"], "Practice")
        self.assertEqual(info["location"], "Sepang")
        self.assertEqual(info["session"], "Practice1")

    def test_ac6_values_equal_what_the_old_subscribe_json_listing_returned(self):
        self._write([_env("SessionInfo", SI)])
        (self.sess / "subscribe.json").write_text(json.dumps({"SessionInfo": SI}))
        info = self._listing()["Practice1"]
        self.assertEqual((info["meeting"], info["session_type"]), ("Malaysian Grand Prix", "Practice"))

    def test_ac6_stale_subscribe_json_is_ignored_by_the_listing(self):
        self._write([_env("SessionInfo", SI)])
        stale = dict(SI, Type="Race", Meeting={"Name": "Wrong GP", "Location": "Nowhere"})
        (self.sess / "subscribe.json").write_text(json.dumps({"SessionInfo": stale}))
        info = self._listing()["Practice1"]
        self.assertEqual((info["meeting"], info["session_type"]), ("Malaysian Grand Prix", "Practice"))

    def test_ac6_live_jsonl_without_session_info_gives_empty_strings_and_no_exception(self):
        self._write([_env("Heartbeat", {})])
        info = self._listing()["Practice1"]
        self.assertEqual((info["meeting"], info["session_type"]), ("", ""))

    def test_ac6_session_info_without_meeting_gives_empty_meeting(self):
        self._write([_env("SessionInfo", {"Type": "Race"})])
        info = self._listing()["Practice1"]
        self.assertEqual((info["meeting"], info["session_type"]), ("", "Race"))

    def test_ac6_junk_and_undecodable_live_jsonl_does_not_break_the_listing_of_other_sessions(self):
        bad = self.cache / "2026" / "16_Sepang" / "Practice3"
        bad.mkdir(parents=True)
        (bad / "live.jsonl").write_bytes(b"123\n[]\nnull\n\xff\xfe\xfa\n")
        self._write([_env("SessionInfo", SI)])
        listing = self._listing()
        self.assertEqual(set(listing), {"Practice1", "Practice3"})
        self.assertEqual(listing["Practice1"]["meeting"], "Malaysian Grand Prix")
        self.assertEqual(listing["Practice3"]["meeting"], "")

    def test_ac6_subscribe_json_only_folder_is_not_listed(self):
        only = self.cache / "2026" / "16_Sepang" / "Practice2"
        only.mkdir(parents=True)
        (only / "subscribe.json").write_text(json.dumps({"SessionInfo": SI}))
        self._write([_env("SessionInfo", SI)])
        self.assertEqual(set(self._listing()), {"Practice1"})

    def test_ac6_subscribe_json_only_legacy_folder_is_not_listed_or_resolved(self):
        legacy = self.cache / "2025_legacy_only"
        legacy.mkdir()
        (legacy / "subscribe.json").write_text(json.dumps({"SessionInfo": SI}))
        self.assertEqual([s["name"] for s in self.f.get_cached_sessions() if s["name"] == "2025_legacy_only"], [])
        self.assertIsNone(self.f.find_cached_session_path("2025_legacy_only"))

    def test_ac6_legacy_folder_with_live_jsonl_only_is_resolved_and_listed_with_info(self):
        legacy = self.cache / "2025_legacy_session"
        legacy.mkdir()
        self._write([_env("SessionInfo", SI)], legacy / "live.jsonl")
        self.assertEqual(self.f.find_cached_session_path("2025_legacy_session"), legacy.resolve())
        info = next(s for s in self.f.get_cached_sessions() if s["name"] == "2025_legacy_session")
        self.assertEqual(info["year"], "2025")
        self.assertEqual(info["meeting"], "Malaysian Grand Prix")
        self.assertEqual(info["location"], "Sepang")
        self.assertEqual(info["session"], "Practice 1")
        self.assertEqual(info["session_type"], "Practice")

    def test_ac6_legacy_folder_without_session_info_does_not_raise(self):
        legacy = self.cache / "2025_legacy_empty"
        legacy.mkdir()
        self._write([_env("Heartbeat", {})], legacy / "live.jsonl")
        info = self.f._build_session_info_legacy(legacy, legacy / "live.jsonl")
        self.assertIn("modified", info)
        self.assertFalse(info.get("meeting"))
        self.assertFalse(info.get("session_type"))

    def test_ac6_find_cached_session_path_resolves_new_style_key_from_live_jsonl_only(self):
        self._write([_env("SessionInfo", SI)])
        self.assertEqual(self.f.find_cached_session_path("2026_16_Sepang_Practice1"), self.sess)


class CachedListingCostIsBounded(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp()) / "cache"
        self.sess = self.cache / "2026" / "16_Sepang" / "Practice1"
        self.sess.mkdir(parents=True)
        self.f = _fetcher(self.cache)

    def _info(self):
        return next(s for s in self.f.get_cached_sessions() if s["session"] == "Practice1")

    def test_ac6_session_info_within_the_first_few_hundred_kib_is_found_in_a_large_file(self):
        rows = _pad_rows(200 * 1024) + [_env("SessionInfo", SI)] + _pad_rows(3 * MIB)
        (self.sess / "live.jsonl").write_text("\n".join(rows) + "\n")
        self.assertEqual(self._info()["meeting"], "Malaysian Grand Prix")

    def test_ac6_session_info_beyond_two_mib_is_not_searched_for(self):
        rows = _pad_rows(2 * MIB + 64 * 1024) + [_env("SessionInfo", SI)]
        (self.sess / "live.jsonl").write_text("\n".join(rows) + "\n")
        info = self._info()
        self.assertEqual((info["meeting"], info["session_type"]), ("", ""))

    def test_ac6_single_over_long_line_does_not_defeat_the_cap(self):
        big = dict(SI, Pad="x" * (3 * MIB))
        (self.sess / "live.jsonl").write_text(_env("SessionInfo", big) + "\n")
        info = self._info()
        self.assertEqual((info["meeting"], info["session_type"]), ("", ""))


class CachedListingMemoisesHitsOnly(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp()) / "cache"
        self.sess = self.cache / "2026" / "16_Sepang" / "Practice1"
        self.sess.mkdir(parents=True)
        self.live = self.sess / "live.jsonl"
        self.f = _fetcher(self.cache)

    def _info(self):
        return next(s for s in self.f.get_cached_sessions() if s["session"] == "Practice1")

    def test_hit_is_memoised_so_an_unchanged_file_is_not_re_read(self):
        self.live.write_text(_env("SessionInfo", dict(SI, Type="Practice")) + "\n")
        self.assertEqual(self._info()["session_type"], "Practice")
        st = self.live.stat()
        self.live.write_text(_env("SessionInfo", dict(SI, Type="Training")) + "\n")
        os.utime(self.live, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(self._info()["session_type"], "Practice")

    def test_miss_is_not_memoised_so_an_in_progress_capture_is_picked_up_later(self):
        self.live.write_text(_env("Heartbeat", {}) + "\n")
        self.assertEqual(self._info()["session_type"], "")
        with self.live.open("a") as fh:
            fh.write(_env("SessionInfo", SI) + "\n")
        info = self._info()
        self.assertEqual((info["meeting"], info["session_type"]), ("Malaysian Grand Prix", "Practice"))

    def test_memo_is_per_path_not_shared_between_sessions(self):
        other = self.cache / "2026" / "16_Sepang" / "Race"
        other.mkdir(parents=True)
        self.live.write_text(_env("SessionInfo", SI) + "\n")
        (other / "live.jsonl").write_text(_env("SessionInfo", dict(SI, Type="Race")) + "\n")
        listing = {s["session"]: s for s in self.f.get_cached_sessions()}
        self.assertEqual(listing["Practice1"]["session_type"], "Practice")
        self.assertEqual(listing["Race"]["session_type"], "Race")

    def test_fetcher_built_without_init_does_not_raise_on_first_listing(self):
        self.live.write_text(_env("SessionInfo", SI) + "\n")
        self.assertFalse(hasattr(self.f, "_session_path_cache"))
        self.assertEqual(len(self.f.get_cached_sessions()), 1)


if __name__ == "__main__":
    unittest.main()
