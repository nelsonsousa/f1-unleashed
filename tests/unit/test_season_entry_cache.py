"""Season entry cache."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from app import config, settings
from app.services import season_entry_cache


class SeasonEntryCacheTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._data_home = Path(self._tmp.name)
        self._cache = self._data_home / "cache"
        for patcher in (
            mock.patch.object(config, "CACHE_DIR", self._cache),
            mock.patch.object(settings, "DATA_HOME", self._data_home),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_update_driver_then_get_driver_round_trips(self):
        season_entry_cache.update_driver(2026, "6", {
            "tla": "HAD", "name": "Hadjar", "team": "Racing Bulls", "colour": "#6C98FF",
        })
        entry = season_entry_cache.get_driver(2026, "6")
        self.assertEqual(entry["tla"], "HAD")
        self.assertEqual(entry["name"], "Hadjar")
        self.assertEqual(entry["team"], "Racing Bulls")
        self.assertEqual(entry["colour"], "#6C98FF")

    def test_get_driver_missing_returns_none(self):
        self.assertIsNone(season_entry_cache.get_driver(2026, "99"))

    def test_update_does_not_overwrite_good_field_with_null(self):
        season_entry_cache.update_driver(2026, "6", {"tla": "HAD", "team": "Racing Bulls"})
        season_entry_cache.update_driver(2026, "6", {"tla": None, "team": "Red Bull Racing"})
        entry = season_entry_cache.get_driver(2026, "6")
        self.assertEqual(entry["tla"], "HAD", "a later None must not clobber a known value")
        self.assertEqual(entry["team"], "Red Bull Racing", "a later real value must still merge in")

    def test_entries_are_scoped_per_year(self):
        season_entry_cache.update_driver(2024, "6", {"tla": "OLD"})
        season_entry_cache.update_driver(2026, "6", {"tla": "HAD"})
        self.assertEqual(season_entry_cache.get_driver(2024, "6")["tla"], "OLD")
        self.assertEqual(season_entry_cache.get_driver(2026, "6")["tla"], "HAD")

    def test_persists_to_per_year_cache_path_with_no_year_bucket(self):
        season_entry_cache.update_driver(2026, "6", {"tla": "HAD", "name": "Hadjar"})
        store_path = self._cache / "2026" / "seasonEntryList.json"
        self.assertTrue(store_path.exists())
        with open(store_path) as f:
            raw = json.load(f)
        self.assertEqual(raw["drivers"]["6"]["tla"], "HAD")
        self.assertNotIn("2026", raw)

        entry = season_entry_cache.get_driver(2026, "6")
        self.assertEqual(entry["name"], "Hadjar")

    def test_nothing_is_written_at_data_home_root(self):
        season_entry_cache.update_driver(2026, "6", {"tla": "HAD"})
        season_entry_cache.update_team(2026, "Racing Bulls", {"colour": "#6C98FF"})
        self.assertFalse((self._data_home / "seasonEntryList.json").exists())

    def test_each_year_has_its_own_file(self):
        season_entry_cache.update_driver(2024, "6", {"tla": "OLD"})
        season_entry_cache.update_driver(2026, "6", {"tla": "HAD"})
        self.assertTrue((self._cache / "2024" / "seasonEntryList.json").exists())
        self.assertTrue((self._cache / "2026" / "seasonEntryList.json").exists())

    def test_legacy_root_file_is_not_read(self):
        legacy = {"2026": {"drivers": {"6": {"tla": "OLD"}}, "teams": {"X": {"colour": "#000000"}}}}
        (self._data_home / "seasonEntryList.json").write_text(json.dumps(legacy))
        self.assertIsNone(season_entry_cache.get_driver(2026, "6"))
        self.assertIsNone(season_entry_cache.get_team(2026, "X"))

    def test_missing_year_file_reads_none_and_creates_nothing(self):
        self.assertIsNone(season_entry_cache.get_driver(2030, "6"))
        self.assertIsNone(season_entry_cache.get_team(2030, "X"))
        self.assertFalse((self._cache / "2030").exists())

    def test_corrupt_year_file_reads_as_empty_and_is_rewritten(self):
        d = self._cache / "2026"
        d.mkdir(parents=True)
        (d / "seasonEntryList.json").write_text("{not json")
        self.assertIsNone(season_entry_cache.get_driver(2026, "6"))
        self.assertTrue(season_entry_cache.update_driver(2026, "6", {"tla": "HAD"}))
        self.assertEqual(season_entry_cache.get_driver(2026, "6")["tla"], "HAD")

    def test_unchanged_update_returns_false_and_does_not_rewrite(self):
        season_entry_cache.update_driver(2026, "6", {"tla": "HAD"})
        self.assertFalse(season_entry_cache.update_driver(2026, "6", {"tla": "HAD"}))
        self.assertFalse(season_entry_cache.update_team(2026, "T", {}))

    def test_update_team_then_get_team_round_trips(self):
        season_entry_cache.update_team(2026, "Racing Bulls", {"colour": "#6C98FF"})
        team = season_entry_cache.get_team(2026, "Racing Bulls")
        self.assertEqual(team["colour"], "#6C98FF")


if __name__ == "__main__":
    unittest.main()
