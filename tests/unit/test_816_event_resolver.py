import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.services import event_key_service as eks

YEAR = 2026


def _s(session_type, start, end, location):
    return {"session_type": session_type, "start_utc": start, "end_utc": end, "location": location}


def _zandvoort():
    return {"event_name": "Dutch Grand Prix", "year": YEAR, "status": "active", "sessions": [
        _s("FP1", "2026-08-21T10:30:00Z", "2026-08-21T11:30:00Z", "Zandvoort"),
        _s("Qualifying", "2026-08-22T14:00:00Z", "2026-08-22T15:00:00Z", "Zandvoort"),
        _s("Grand Prix", "2026-08-23T13:00:00Z", "2026-08-23T15:00:00Z", "Zandvoort"),
    ]}


def _monza():
    return {"event_name": "Italian Grand Prix", "year": YEAR, "status": "active", "sessions": [
        _s("FP1", "2026-09-04T10:30:00Z", "2026-09-04T11:30:00Z", "Monza"),
        _s("Grand Prix", "2026-09-06T13:00:00Z", "2026-09-06T15:00:00Z", "Monza"),
    ]}


class ResolverBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "cache"
        self.root.mkdir()
        self.events = [_zandvoort(), _monza()]
        patcher = mock.patch.object(
            eks, "_load_calendar_store",
            side_effect=lambda year: {"events": [e for e in self.events if e["year"] == year]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def mkfolder(self, name, *sessions):
        folder = self.root / str(YEAR) / name
        folder.mkdir(parents=True, exist_ok=True)
        for s in sessions:
            (folder / s).mkdir()
        return folder


class LocateTest(ResolverBase):
    def test_locate_by_event_name_computes_location_date_key(self):
        got = eks.locate(YEAR, name="Dutch Grand Prix", cache_root=self.root)
        self.assertEqual(got["cache_key"], "Zandvoort_2026-08-23")
        self.assertEqual(got["source"], "computed")
        self.assertFalse(got["exists"])
        self.assertEqual(got["folder"], self.root / "2026" / "Zandvoort_2026-08-23")

    def test_locate_by_location_alias_and_case(self):
        self.assertEqual(eks.locate(YEAR, location="zandvoort", cache_root=self.root)["cache_key"],
                         "Zandvoort_2026-08-23")

    def test_locate_by_session_id(self):
        got = eks.locate(YEAR, session_id="2026_Monza_2026-09-06_Qualifying", cache_root=self.root)
        self.assertEqual(got["cache_key"], "Monza_2026-09-06")
        self.assertEqual(got["session"], "Qualifying")

    def test_locate_by_instant_inside_a_session(self):
        got = eks.locate(YEAR, instant=datetime(2026, 8, 22, 14, 30, tzinfo=timezone.utc), cache_root=self.root)
        self.assertEqual(got["cache_key"], "Zandvoort_2026-08-23")

    def test_locate_by_instant_on_an_event_day_outside_sessions(self):
        got = eks.locate(YEAR, instant=datetime(2026, 9, 6, 20, 0, tzinfo=timezone.utc), cache_root=self.root)
        self.assertEqual(got["cache_key"], "Monza_2026-09-06")

    def test_locate_by_date(self):
        self.assertEqual(eks.locate(YEAR, date="2026-09-04", cache_root=self.root)["cache_key"],
                         "Monza_2026-09-06")

    def test_locate_unknown_inputs_give_none(self):
        for kwargs in ({"name": "Nowhere Grand Prix"}, {"location": "Atlantis"}, {"date": "2026-01-01"},
                       {"session_id": "garbage"}, {"instant": datetime(2026, 1, 1, tzinfo=timezone.utc)}, {}):
            with self.subTest(kwargs=kwargs):
                self.assertIsNone(eks.locate(YEAR, cache_root=self.root, **kwargs))

    def test_no_calendar_for_the_year_means_no_events(self):
        self.assertIsNone(eks.locate(2031, name="Dutch Grand Prix", cache_root=self.root))

    def test_existing_legacy_folder_is_returned_as_is(self):
        self.mkfolder("2026-08-23_Zandvoort", "Race")
        got = eks.locate(YEAR, name="Dutch Grand Prix", cache_root=self.root)
        self.assertEqual(got["cache_key"], "2026-08-23_Zandvoort")
        self.assertTrue(got["legacy"])
        self.assertTrue(got["exists"])
        self.assertEqual(got["source"], "folder")

    def test_existing_new_folder_is_preferred_over_legacy_sibling(self):
        self.mkfolder("2026-08-23_Zandvoort")
        self.mkfolder("Zandvoort_2026-08-23")
        got = eks.locate(YEAR, location="Zandvoort", cache_root=self.root)
        self.assertEqual(got["cache_key"], "Zandvoort_2026-08-23")

    def test_register_entry_wins_over_an_unregistered_folder(self):
        self.mkfolder("2026-08-23_Zandvoort")
        self.mkfolder("Zandvoort_2026-08-23")
        eks.save_register(self.root, YEAR, {"schema": 1, "year": YEAR, "events": {
            "2026-08-23_Zandvoort": {"folder": "2026-08-23_Zandvoort", "location": "Zandvoort",
                                     "date": "2026-08-23", "names": {}, "sessions": {}}}})
        got = eks.locate(YEAR, location="Zandvoort", cache_root=self.root)
        self.assertEqual(got["cache_key"], "2026-08-23_Zandvoort")
        self.assertEqual(got["source"], "register")

    def test_postponed_event_keeps_its_locked_folder(self):
        self.mkfolder("Monza_2026-09-13")
        got = eks.locate(YEAR, name="Italian Grand Prix", cache_root=self.root)
        self.assertEqual(got["cache_key"], "Monza_2026-09-13")

    def test_archive_folder_takes_the_date_from_the_session(self):
        got = eks.locate(2019, location="Spa", date="2019-09-01", cache_root=self.root)
        self.assertEqual(got["cache_key"], "Spa_2019-09-01")
        self.assertEqual(got["source"], "computed")

    def test_locate_by_name_works_from_the_register_when_calendar_is_gone(self):
        self.events = []
        self.mkfolder("Zandvoort_2026-08-23")
        eks.save_register(self.root, YEAR, {"schema": 1, "year": YEAR, "events": {
            "Zandvoort_2026-08-23": {"folder": "Zandvoort_2026-08-23", "location": "Zandvoort",
                                     "date": "2026-08-23", "names": {"event": ["Dutch Grand Prix"]},
                                     "sessions": {}}}})
        self.assertEqual(eks.locate(YEAR, name="Dutch Grand Prix", cache_root=self.root)["cache_key"],
                         "Zandvoort_2026-08-23")

    def test_locate_never_creates_anything(self):
        eks.locate(YEAR, name="Dutch Grand Prix", cache_root=self.root)
        self.assertEqual(list(self.root.iterdir()), [])


class EnsureEventFolderTest(ResolverBase):
    def test_creates_the_folder_and_records_it_in_the_register(self):
        got = eks.ensure_event_folder(YEAR, name="Dutch Grand Prix", cache_root=self.root)
        self.assertTrue((self.root / "2026" / "Zandvoort_2026-08-23").is_dir())
        self.assertTrue(got["exists"])
        register = json.loads((self.root / "2026" / "cache_register.json").read_text())
        entry = register["events"]["Zandvoort_2026-08-23"]
        self.assertEqual(entry["date"], "2026-08-23")
        self.assertIn("Dutch Grand Prix", entry["names"]["event"])

    def test_creates_the_session_folder_when_a_session_is_asked_for(self):
        got = eks.ensure_event_folder(YEAR, location="Monza", session="Practice 1", cache_root=self.root)
        self.assertEqual(got["session_folder"], self.root / "2026" / "Monza_2026-09-06" / "Practice1")
        self.assertTrue(got["session_folder"].is_dir())

    def test_second_call_is_idempotent(self):
        eks.ensure_event_folder(YEAR, name="Dutch Grand Prix", cache_root=self.root)
        path = self.root / "2026" / "cache_register.json"
        first = path.read_text()
        got = eks.ensure_event_folder(YEAR, name="Dutch Grand Prix", cache_root=self.root)
        self.assertEqual(path.read_text(), first)
        self.assertEqual(got["cache_key"], "Zandvoort_2026-08-23")

    def test_existing_legacy_folder_is_reused_not_duplicated(self):
        self.mkfolder("2026-08-23_Zandvoort")
        got = eks.ensure_event_folder(YEAR, name="Dutch Grand Prix", cache_root=self.root)
        self.assertEqual(got["cache_key"], "2026-08-23_Zandvoort")
        self.assertEqual(sorted(p.name for p in (self.root / "2026").iterdir() if p.is_dir()),
                         ["2026-08-23_Zandvoort"])
        register = json.loads((self.root / "2026" / "cache_register.json").read_text())
        self.assertTrue(register["events"]["2026-08-23_Zandvoort"]["legacy_shape"])

    def test_unknown_event_creates_nothing(self):
        self.assertIsNone(eks.ensure_event_folder(YEAR, name="Nowhere Grand Prix", cache_root=self.root))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_archive_event_without_calendar_is_created_from_location_and_date(self):
        got = eks.ensure_event_folder(2019, location="Spa", date="2019-09-01", cache_root=self.root)
        self.assertEqual(got["cache_key"], "Spa_2019-09-01")
        self.assertTrue((self.root / "2019" / "Spa_2019-09-01").is_dir())
        self.assertTrue((self.root / "2019" / "cache_register.json").exists())


class EventForCacheKeyTest(ResolverBase):
    def test_new_shape_key(self):
        got = eks.event_for_cache_key(YEAR, "Monza_2026-09-06", cache_root=self.root)
        self.assertEqual(got["event_name"], "Italian Grand Prix")

    def test_legacy_shape_key(self):
        got = eks.event_for_cache_key(YEAR, "2026-09-06_Monza", cache_root=self.root)
        self.assertEqual(got["event_name"], "Italian Grand Prix")

    def test_unknown_or_undated_key_gives_none(self):
        self.assertIsNone(eks.event_for_cache_key(YEAR, "Atlantis_2026-01-01", cache_root=self.root))
        self.assertIsNone(eks.event_for_cache_key(YEAR, "0_Monza", cache_root=self.root))

    def test_falls_back_to_the_register_without_a_calendar(self):
        self.events = []
        eks.save_register(self.root, YEAR, {"schema": 1, "year": YEAR, "events": {
            "Monza_2026-09-06": {"folder": "Monza_2026-09-06", "location": "Monza", "date": "2026-09-06",
                                 "names": {"event": ["Italian Grand Prix"]}, "sessions": {}}}})
        got = eks.event_for_cache_key(YEAR, "Monza_2026-09-06", cache_root=self.root)
        self.assertEqual(got["event_name"], "Italian Grand Prix")

    def test_resolve_event_name_for_cache_key_delegates(self):
        self.assertEqual(eks.resolve_event_name_for_cache_key(YEAR, "2026-08-23_Zandvoort"), "Dutch Grand Prix")
        self.assertEqual(eks.resolve_event_name_for_cache_key(YEAR, "Zandvoort_2026-08-23"), "Dutch Grand Prix")


class PublicResolversDelegateTest(ResolverBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch("app.config.CACHE_DIR", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_resolve_cache_key_for_event_prefers_the_existing_legacy_folder(self):
        self.mkfolder("2026-08-23_Zandvoort")
        got = eks.resolve_cache_key_for_event(YEAR, "Dutch Grand Prix")
        self.assertEqual(got["cache_key"], "2026-08-23_Zandvoort")
        self.assertEqual(got["event_name"], "Dutch Grand Prix")
        self.assertEqual(got["location"], "Zandvoort")

    def test_resolve_cache_key_for_location_computes_when_no_folder(self):
        self.assertEqual(eks.resolve_cache_key_for_location(YEAR, "Monza")["cache_key"], "Monza_2026-09-06")

    def test_resolve_round_keys_reports_the_existing_folder(self):
        self.mkfolder("2026-09-06_Monza")
        keys = eks.resolve_round_keys(YEAR)
        self.assertEqual(keys["Italian Grand Prix"]["cache_key"], "2026-09-06_Monza")
        self.assertEqual(keys["Dutch Grand Prix"]["cache_key"], "Zandvoort_2026-08-23")
        self.assertEqual(keys["Italian Grand Prix"]["round_key"], "2")

    def test_resolvers_never_create_folders(self):
        eks.resolve_cache_key_for_event(YEAR, "Dutch Grand Prix")
        eks.resolve_round_keys(YEAR)
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
