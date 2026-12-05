import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import event_key_service as eks

YEAR = 2026


def _session(session_type, start, location="Miami"):
    return {"session_type": session_type, "start_utc": start,
            "end_utc": start.replace("T", "T", 1), "location": location}


def _miami(gp="2026-05-03T20:00:00Z"):
    return {
        "event_name": "Miami Grand Prix", "year": YEAR, "status": "active",
        "sessions": [
            _session("FP1", "2026-05-01T16:30:00Z"),
            _session("Sprint Qualifying", "2026-05-01T20:30:00Z"),
            _session("Sprint", "2026-05-02T16:00:00Z"),
            _session("Qualifying", "2026-05-02T20:00:00Z"),
            _session("Grand Prix", gp),
        ],
    }


def _baku():
    return {
        "event_name": "Azerbaijan Grand Prix", "year": YEAR, "status": "active",
        "sessions": [
            _session("FP1", "2026-09-24T09:30:00Z", "Baku"),
            _session("Grand Prix", "2026-09-26T11:00:00Z", "Baku"),
        ],
    }


class RegisterTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "cache"
        self.root.mkdir()
        self.events = []
        patcher = mock.patch.object(
            eks, "_load_calendar_store",
            side_effect=lambda year: {"events": [e for e in self.events if e["year"] == year]})
        patcher.start()
        self.addCleanup(patcher.stop)

    def mkfolder(self, name, *sessions, year=YEAR):
        folder = self.root / str(year) / name
        folder.mkdir(parents=True, exist_ok=True)
        for s in sessions:
            (folder / s).mkdir()
        return folder

    def register_file(self, year=YEAR):
        return self.root / str(year) / "cache_register.json"


class LoadAndSave(RegisterTestBase):
    def test_register_lives_in_the_season_folder(self):
        self.assertEqual(eks.register_path(self.root, YEAR), self.root / "2026" / "cache_register.json")

    def test_load_missing_returns_empty_register_and_creates_nothing(self):
        register = eks.load_register(self.root, YEAR)
        self.assertEqual(register, {"schema": 1, "year": YEAR, "events": {}})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_load_corrupt_file_returns_empty_register(self):
        self.mkfolder("Miami_2026-05-03")
        self.register_file().write_text("{not json")
        self.assertEqual(eks.load_register(self.root, YEAR)["events"], {})

    def test_save_then_load_round_trips_and_creates_the_season_folder(self):
        register = {"schema": 1, "year": YEAR, "events": {"Miami_2026-05-03": {"folder": "Miami_2026-05-03"}}}
        path = eks.save_register(self.root, YEAR, register)
        self.assertEqual(path, self.register_file())
        self.assertEqual(eks.load_register(self.root, YEAR), register)

    def test_save_leaves_no_temporary_files(self):
        eks.save_register(self.root, YEAR, eks.load_register(self.root, YEAR))
        self.assertEqual([p.name for p in (self.root / "2026").iterdir()], ["cache_register.json"])

    def test_failed_save_keeps_the_previous_file_and_leaves_no_temporary_file(self):
        first = {"schema": 1, "year": YEAR, "events": {"A_2026-01-01": {"folder": "A_2026-01-01"}}}
        eks.save_register(self.root, YEAR, first)
        second = {"schema": 1, "year": YEAR, "events": {}}
        with mock.patch.object(os, "replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                eks.save_register(self.root, YEAR, second)
        self.assertEqual(eks.load_register(self.root, YEAR), first)
        self.assertEqual([p.name for p in (self.root / "2026").iterdir()], ["cache_register.json"])


class QueryNames(RegisterTestBase):
    def test_official_and_circuit_names_are_included_when_supplied(self):
        names = eks.collect_query_names(
            event=_miami(),
            official_names=["FORMULA 1 CRYPTO.COM MIAMI GRAND PRIX 2026"],
            circuit_names=["Miami International Autodrome"])
        self.assertEqual(names["official"], ["FORMULA 1 CRYPTO.COM MIAMI GRAND PRIX 2026"])
        self.assertEqual(names["circuit"], ["Miami International Autodrome"])

    def test_names_are_deduplicated_and_blank_values_dropped(self):
        names = eks.collect_query_names(event=_miami(), official_names=["X", "X", "", None])
        self.assertEqual(names["official"], ["X"])

    def test_without_an_event_only_the_supplied_location_is_used(self):
        names = eks.collect_query_names(location="Zandvoort")
        self.assertEqual(names["location"], ["Zandvoort"])
        self.assertEqual(names["event"], [])

    def test_session_names_map_calendar_types_to_folder_names(self):
        self.assertEqual(eks.canonical_session_name("FP2"), "Practice2")
        self.assertEqual(eks.canonical_session_name("Grand Prix"), "Race")
        self.assertEqual(eks.canonical_session_name("Sprint Qualifying"), "SprintQualifying")
        self.assertEqual(eks.canonical_session_name("Qualifying"), "Qualifying")
        self.assertEqual(eks.canonical_session_name("Race"), "Race")


class Backfill(RegisterTestBase):
    def test_backfills_new_and_legacy_folders_with_their_sessions(self):
        self.mkfolder("Miami_2026-05-03", "Practice1", "Race")
        self.mkfolder("2026-09-26_Baku", "Qualifying")
        register = eks.backfill_register(self.root, YEAR)
        new = register["events"]["Miami_2026-05-03"]
        legacy = register["events"]["2026-09-26_Baku"]
        self.assertEqual((new["location"], new["date"], new["legacy_shape"]), ("Miami", "2026-05-03", False))
        self.assertEqual((legacy["location"], legacy["date"], legacy["legacy_shape"]), ("Baku", "2026-09-26", True))
        self.assertEqual(sorted(new["sessions"]), ["Practice1", "Race"])
        self.assertTrue(new["sessions"]["Race"]["folder_present"])
        self.assertEqual(sorted(legacy["sessions"]), ["Qualifying"])

    def test_ignores_files_and_undated_folders(self):
        self.mkfolder("Miami_2026-05-03")
        self.mkfolder("0_Barcelona")
        self.mkfolder("01_Testville")
        (self.root / "2026" / "schedule.json").write_text("{}")
        register = eks.backfill_register(self.root, YEAR)
        self.assertEqual(sorted(register["events"]), ["Miami_2026-05-03"])

    def test_calendar_enriches_a_legacy_folder_for_the_same_event(self):
        self.events = [_baku()]
        self.mkfolder("2026-09-26_Baku")
        entry = eks.backfill_register(self.root, YEAR)["events"]["2026-09-26_Baku"]
        self.assertEqual(entry["names"]["event"], ["Azerbaijan Grand Prix"])
        self.assertTrue(entry["legacy_shape"])

    def test_folder_without_a_calendar_event_is_recorded_from_the_folder_alone(self):
        self.mkfolder("Imola_2026-05-17")
        entry = eks.backfill_register(self.root, YEAR)["events"]["Imola_2026-05-17"]
        self.assertEqual(entry["date_source"], "folder")
        self.assertEqual(entry["names"]["event"], [])
        self.assertIn("Imola", entry["names"]["location"])

    def test_calendar_event_without_a_folder_is_not_registered(self):
        self.events = [_miami(), _baku()]
        self.mkfolder("Miami_2026-05-03")
        self.assertEqual(sorted(eks.backfill_register(self.root, YEAR)["events"]), ["Miami_2026-05-03"])

    def test_no_calendar_for_the_year_means_zero_calendar_events(self):
        self.events = [_miami()]
        self.mkfolder("Imola_2027-05-17", year=2027)
        entry = eks.backfill_register(self.root, 2027)["events"]["Imola_2027-05-17"]
        self.assertEqual(entry["names"]["event"], [])

    def test_postponed_event_keeps_the_folder_date_and_records_the_calendar_date(self):
        self.events = [_miami(gp="2026-05-10T20:00:00Z")]
        self.mkfolder("Miami_2026-05-03")
        entry = eks.backfill_register(self.root, YEAR)["events"]["Miami_2026-05-03"]
        self.assertEqual(entry["date"], "2026-05-03")
        self.assertEqual(entry["calendar_date"], "2026-05-10")
        self.assertEqual(entry["date_source"], "folder")
        self.assertIn("Miami Grand Prix", entry["names"]["event"])

    def test_backfill_is_idempotent(self):
        self.events = [_miami()]
        self.mkfolder("Miami_2026-05-03", "Race")
        self.mkfolder("2026-09-26_Baku")
        first = eks.backfill_register(self.root, YEAR)
        second = eks.backfill_register(self.root, YEAR, register=json.loads(json.dumps(first)))
        self.assertEqual(first, second)

    def test_existing_entries_and_names_are_never_dropped_or_relocked(self):
        self.events = [_miami(gp="2026-05-10T20:00:00Z")]
        self.mkfolder("Miami_2026-05-03")
        register = eks.load_register(self.root, YEAR)
        register["events"]["Miami_2026-05-03"] = {
            "folder": "Miami_2026-05-03", "location": "Miami", "date": "2026-05-03",
            "date_source": "calendar", "legacy_shape": False,
            "names": {"event": ["Old Name"], "location": [], "official": ["OFFICIAL"], "circuit": []},
            "sessions": {},
        }
        register["events"]["Gone_2026-01-01"] = {"folder": "Gone_2026-01-01", "date": "2026-01-01"}
        out = eks.backfill_register(self.root, YEAR, register=register)
        entry = out["events"]["Miami_2026-05-03"]
        self.assertEqual(entry["date"], "2026-05-03")
        self.assertEqual(entry["date_source"], "calendar")
        self.assertIn("Old Name", entry["names"]["event"])
        self.assertIn("Miami Grand Prix", entry["names"]["event"])
        self.assertEqual(entry["names"]["official"], ["OFFICIAL"])
        self.assertIn("Gone_2026-01-01", out["events"])


class RecordEvent(RegisterTestBase):
    def test_record_event_adds_supplied_official_and_circuit_names(self):
        self.mkfolder("Miami_2026-05-03")
        register = eks.backfill_register(self.root, YEAR)
        eks.record_event(register, "Miami_2026-05-03", official_names=["OFF"], circuit_names=["Autodrome"])
        eks.record_event(register, "Miami_2026-05-03", official_names=["OFF", "OFF2"])
        names = register["events"]["Miami_2026-05-03"]["names"]
        self.assertEqual(names["official"], ["OFF", "OFF2"])
        self.assertEqual(names["circuit"], ["Autodrome"])

    def test_record_event_creates_an_entry_for_a_new_folder(self):
        register = eks.load_register(self.root, YEAR)
        eks.record_event(register, "Zandvoort_2026-08-23", event=None)
        entry = register["events"]["Zandvoort_2026-08-23"]
        self.assertEqual((entry["location"], entry["date"]), ("Zandvoort", "2026-08-23"))

    def test_record_event_rejects_an_undated_key(self):
        register = eks.load_register(self.root, YEAR)
        with self.assertRaises(ValueError):
            eks.record_event(register, "0_Barcelona")


class RefreshAndSelfContainment(RegisterTestBase):
    def test_refresh_writes_the_register_inside_the_season_folder(self):
        self.mkfolder("Miami_2026-05-03", "Race")
        eks.refresh_register(self.root, YEAR)
        self.assertTrue(self.register_file().is_file())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["2026"])

    def test_refresh_does_not_rewrite_an_unchanged_register(self):
        self.mkfolder("Miami_2026-05-03")
        eks.refresh_register(self.root, YEAR)
        with mock.patch.object(eks, "save_register") as save:
            eks.refresh_register(self.root, YEAR)
        save.assert_not_called()

    def test_refresh_creates_nothing_for_a_season_with_no_folders(self):
        eks.refresh_register(self.root, 2027)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_season_folder_copied_elsewhere_is_complete_on_its_own(self):
        self.events = [_miami()]
        self.mkfolder("Miami_2026-05-03", "Race")
        self.mkfolder("Imola_2025-05-18", year=2025)
        eks.refresh_register(self.root, 2026)
        eks.refresh_register(self.root, 2025)
        import shutil
        other = Path(self._tmp.name) / "archive"
        other.mkdir()
        shutil.copytree(self.root / "2026", other / "2026")
        self.events = []
        copied = eks.load_register(other, 2026)
        self.assertEqual(sorted(copied["events"]), ["Miami_2026-05-03"])
        self.assertIn("Miami Grand Prix", copied["events"]["Miami_2026-05-03"]["names"]["event"])
        self.assertNotIn("2025", self.register_file().read_text())

    def test_no_root_level_registry_file_is_created(self):
        self.events = [_miami()]
        self.mkfolder("Miami_2026-05-03")
        eks.refresh_register(self.root, YEAR)
        eks.resolve_round_keys(YEAR)
        self.assertFalse((self.root / "event_key_registry.json").exists())
        self.assertFalse((self.root.parent / "event_key_registry.json").exists())
