import asyncio
import json
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import config, main
from app.routers import races
from app.services import event_key_service as eks
from app.services import live_capture
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session
from tests.regression import test_capture_not_stopped_by_chequered as monitor_harness
from tests.unit.test_816_event_resolver import ResolverBase, YEAR, _monza, _zandvoort


def _meeting(location="Zandvoort", sessions=None):
    return Meeting(key=1, name="Dutch Grand Prix", official_name="DUTCH GRAND PRIX 2026",
                   location=location, country="Netherlands", circuit="CZ", number=14,
                   sessions=sessions or [])


def _session(name="Race", stype="Race", start=None, offset=None, path="2026/x/"):
    return Session(key=7, name=name, type=stype, path=path, start_date=start, end_date=None,
                   gmt_offset=offset)


class CallerBase(ResolverBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(config, "CACHE_DIR", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)

    def season(self):
        return self.root / str(YEAR)

    def register(self):
        return json.loads((self.season() / "cache_register.json").read_text())


class EnsureLiveEventFolderTest(CallerBase):
    NOW = datetime(2026, 10, 9, 12, 52, tzinfo=timezone.utc)

    def test_calendar_location_gives_the_event_key_and_creates_the_folder(self):
        got = eks.ensure_live_event_folder(YEAR, "Zandvoort", "Dutch Grand Prix", now=self.NOW)
        self.assertEqual(got["cache_key"], "Zandvoort_2026-08-23")
        self.assertTrue((self.season() / "Zandvoort_2026-08-23").is_dir())
        self.assertIn("Zandvoort_2026-08-23", self.register()["events"])

    def test_location_outside_the_calendar_is_keyed_by_the_utc_date_never_by_zero(self):
        got = eks.ensure_live_event_folder(YEAR, "Singapore", "Singapore Grand Prix", now=self.NOW)
        self.assertEqual(got["cache_key"], "Singapore_2026-10-09")
        self.assertTrue((self.season() / "Singapore_2026-10-09").is_dir())
        self.assertEqual([p.name for p in self.season().iterdir() if p.name.startswith("0_")], [])

    def test_late_evening_utc_date_is_used_not_the_local_date(self):
        late = datetime(2026, 10, 9, 23, 30, tzinfo=timezone(timedelta(hours=-5)))
        got = eks.ensure_live_event_folder(YEAR, "Singapore", None, now=late)
        self.assertEqual(got["cache_key"], "Singapore_2026-10-10")

    def test_missing_location_falls_back_to_the_event_name_with_a_date(self):
        got = eks.ensure_live_event_folder(YEAR, "", "Atlantis Grand Prix", now=self.NOW)
        self.assertEqual(got["cache_key"], "Atlantis-Grand-Prix_2026-10-09")

    def test_nothing_to_go_on_gives_none_and_creates_nothing(self):
        self.assertIsNone(eks.ensure_live_event_folder(YEAR, "", "", now=self.NOW))
        self.assertFalse(self.season().exists())

    def test_existing_legacy_folder_is_returned_as_is(self):
        self.mkfolder("2026-08-23_Zandvoort")
        got = eks.ensure_live_event_folder(YEAR, "Zandvoort", "Dutch Grand Prix", now=self.NOW)
        self.assertEqual(got["cache_key"], "2026-08-23_Zandvoort")
        self.assertFalse((self.season() / "Zandvoort_2026-08-23").exists())


class EventSessionStartsTest(CallerBase):
    def test_starts_of_the_event_matched_by_name_and_location_without_duplicates(self):
        got = eks.event_session_starts(YEAR, "Dutch Grand Prix", "Zandvoort")
        self.assertEqual(got, [datetime(2026, 8, 21, 10, 30, tzinfo=timezone.utc),
                               datetime(2026, 8, 22, 14, 0, tzinfo=timezone.utc),
                               datetime(2026, 8, 23, 13, 0, tzinfo=timezone.utc)])

    def test_unknown_event_gives_an_empty_list(self):
        self.assertEqual(eks.event_session_starts(YEAR, "Nope Grand Prix", "Atlantis"), [])

    def test_a_session_with_a_bad_start_is_skipped(self):
        self.events[1]["sessions"][0]["start_utc"] = "not a time"
        got = eks.event_session_starts(YEAR, "Italian Grand Prix", "")
        self.assertEqual(got, [datetime(2026, 9, 6, 13, 0, tzinfo=timezone.utc)])


class FetcherFolderTest(CallerBase):
    def setUp(self):
        super().setUp()
        self.fetcher = LiveTimingFetcher(cache_dir=str(self.root))

    def test_calendar_event_resolves_to_location_date_without_creating_anything(self):
        path = self.fetcher._get_session_cache_dir(YEAR, _meeting(), _session())
        self.assertEqual(path, self.season() / "Zandvoort_2026-08-23" / "Race")
        self.assertFalse((self.season() / "Zandvoort_2026-08-23").exists())

    def test_is_session_cached_never_creates_folders(self):
        self.assertFalse(self.fetcher.is_session_cached(YEAR, _meeting(), _session()))
        self.assertFalse((self.season() / "Zandvoort_2026-08-23").exists())

    def test_ensure_creates_the_event_folder_and_the_register_entry(self):
        path = self.fetcher._get_session_cache_dir(YEAR, _meeting(), _session(), ensure=True)
        self.assertEqual(path, self.season() / "Zandvoort_2026-08-23" / "Race")
        self.assertTrue((self.season() / "Zandvoort_2026-08-23").is_dir())
        self.assertIn("Zandvoort_2026-08-23", self.register()["events"])

    def test_existing_legacy_folder_is_used(self):
        self.mkfolder("2026-08-23_Zandvoort")
        path = self.fetcher._get_session_cache_dir(YEAR, _meeting(), _session())
        self.assertEqual(path, self.season() / "2026-08-23_Zandvoort" / "Race")

    def test_outside_the_calendar_the_race_session_date_gives_the_key(self):
        race = _session("Race", "Race", datetime(2026, 10, 4, 15, 0, tzinfo=timezone.utc))
        fp1 = _session("Practice 1", "Practice", datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc))
        meeting = _meeting("Sepang", [fp1, race])
        path = self.fetcher._get_session_cache_dir(YEAR, meeting, fp1)
        self.assertEqual(path, self.season() / "Sepang_2026-10-04" / "Practice1")
        self.assertEqual([p.name for p in self.season().glob("1*_*")], [])

    def test_outside_the_calendar_naive_local_start_is_converted_with_the_gmt_offset(self):
        race = _session("Race", "Race", datetime(2026, 10, 4, 2, 0), offset="+08:00:00")
        meeting = _meeting("Sepang", [race])
        path = self.fetcher._get_session_cache_dir(YEAR, meeting, race)
        self.assertEqual(path, self.season() / "Sepang_2026-10-03" / "Race")

    def test_outside_the_calendar_without_a_race_the_last_session_date_is_used(self):
        fp1 = _session("Practice 1", "Practice", datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc))
        q = _session("Qualifying", "Qualifying", datetime(2026, 10, 3, 9, 0, tzinfo=timezone.utc))
        meeting = _meeting("Sepang", [fp1, q])
        self.assertEqual(self.fetcher._get_session_cache_dir(YEAR, meeting, fp1),
                         self.season() / "Sepang_2026-10-03" / "Practice1")

    def test_outside_the_calendar_without_start_dates_the_archive_path_date_is_used(self):
        session = _session(path="2026/2026-10-04_Malaysian_Grand_Prix/2026-10-04_Race/")
        meeting = _meeting("Sepang", [session])
        self.assertEqual(self.fetcher._get_session_cache_dir(YEAR, meeting, session),
                         self.season() / "Sepang_2026-10-04" / "Race")

    def test_outside_the_calendar_without_any_date_raises_and_creates_nothing(self):
        meeting = _meeting("Sepang", [_session()])
        with self.assertRaises(ValueError):
            self.fetcher._get_session_cache_dir(YEAR, meeting, meeting.sessions[0], ensure=True)
        self.assertFalse(self.season().exists())

    def test_fetch_session_ensures_the_event_folder_before_downloading(self):
        session = _session()
        fetcher = self.fetcher

        async def run():
            with mock.patch.object(LiveTimingFetcher, "_fetch_json_file",
                                   mock.AsyncMock(side_effect=RuntimeError("stop here"))):
                with self.assertRaises(RuntimeError):
                    await fetcher.fetch_session(YEAR, _meeting(), session)

        asyncio.run(run())
        self.assertTrue((self.season() / "Zandvoort_2026-08-23" / "Race").is_dir())
        self.assertIn("Zandvoort_2026-08-23", self.register()["events"])


class CachedListingKeyShapeTest(CallerBase):
    def _session_dir(self, event_folder):
        d = self.season() / event_folder / "Race"
        d.mkdir(parents=True)
        (d / "live.jsonl").write_text(json.dumps({"x": 1}) + "\n")

    def test_location_is_read_from_either_key_shape(self):
        for folder in ("Zandvoort_2026-08-23", "2026-09-06_Monza", "Las-Vegas_2026-11-22"):
            self._session_dir(folder)
        listing = {s["event"]: s for s in LiveTimingFetcher(cache_dir=str(self.root)).get_cached_sessions()}
        self.assertEqual(listing["Zandvoort_2026-08-23"]["location"], "Zandvoort")
        self.assertEqual(listing["2026-09-06_Monza"]["location"], "Monza")
        self.assertEqual(listing["Las-Vegas_2026-11-22"]["location"], "Las-Vegas")
        self.assertEqual(listing["Zandvoort_2026-08-23"]["name"], "2026_Zandvoort_2026-08-23_Race")

    def test_an_undated_legacy_folder_still_lists_with_its_old_location_rule(self):
        self._session_dir("0_Sepang")
        listing = LiveTimingFetcher(cache_dir=str(self.root)).get_cached_sessions()
        self.assertEqual(listing[0]["location"], "Sepang")


class RacesRouterKeyTest(CallerBase):
    def _now(self, when):
        class Fixed(datetime):
            @classmethod
            def now(cls, tz=None):
                return when
        return mock.patch.object(races, "datetime", Fixed)

    def test_calendar_location_gives_the_event_key_and_creates_the_folder(self):
        with self._now(datetime(2026, 8, 22, 14, 0, tzinfo=timezone.utc)):
            self.assertEqual(races._event_key_for_location("Zandvoort"), "Zandvoort_2026-08-23")
        self.assertTrue((self.season() / "Zandvoort_2026-08-23").is_dir())

    def test_location_outside_the_calendar_gets_a_dated_key_not_none(self):
        with self._now(datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)):
            self.assertEqual(races._event_key_for_location("Singapore"), "Singapore_2026-10-09")

    def test_failure_in_the_resolver_gives_none(self):
        with self._now(datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)), \
                mock.patch.object(eks, "ensure_live_event_folder", side_effect=OSError("disk")):
            self.assertIsNone(races._event_key_for_location("Singapore"))

    def test_schedule_tolerates_an_event_whose_key_is_none(self):
        info = {"Dutch Grand Prix": {"round_key": "1", "location": "Zandvoort", "cache_key": None}}
        self.assertEqual(races._track_flags(YEAR, info["Dutch Grand Prix"]["cache_key"]),
                         {"track_map": False, "calibrated": False})


class TrackMapBuildFolderTest(CallerBase):
    def _build(self):
        sync = mock.Mock()
        with mock.patch.object(main, "_build_track_map_sync", sync):
            asyncio.run(main._build_track_map_for_event(YEAR, "Dutch Grand Prix", "x.pdf", 1))
        return sync

    def test_generator_asks_for_the_folder_through_ensure(self):
        sync = self._build()
        event_dir = sync.call_args.args[4]
        self.assertEqual(event_dir, self.season() / "Zandvoort_2026-08-23")
        self.assertTrue(event_dir.is_dir())
        self.assertIn("Zandvoort_2026-08-23", self.register()["events"])
        self.assertEqual(sync.call_args.args[5], "Zandvoort")

    def test_generator_uses_an_existing_legacy_folder(self):
        self.mkfolder("2026-08-23_Zandvoort")
        sync = self._build()
        self.assertEqual(sync.call_args.args[4], self.season() / "2026-08-23_Zandvoort")
        self.assertFalse((self.season() / "Zandvoort_2026-08-23").exists())

    def test_unknown_event_builds_nothing_and_creates_nothing(self):
        sync = mock.Mock()
        with mock.patch.object(main, "_build_track_map_sync", sync):
            asyncio.run(main._build_track_map_for_event(YEAR, "Nowhere Grand Prix", "x.pdf", 1))
        sync.assert_not_called()
        self.assertFalse(self.season().exists())

    def test_notice_is_not_built_for_an_event_without_a_key(self):
        event = {"year": YEAR, "event_name": "Dutch Grand Prix"}
        with mock.patch.object(eks, "resolve_event",
                               return_value={"round_key": "1", "location": "Z", "cache_key": None}):
            self.assertIsNone(main._track_map_notice_for(event, datetime(2026, 8, 21, tzinfo=timezone.utc)))

    def test_notice_carries_the_resolved_key(self):
        event = {"year": YEAR, "event_name": "Dutch Grand Prix"}
        start = datetime(2026, 8, 21, tzinfo=timezone.utc)
        notice = main._track_map_notice_for(event, start)
        self.assertEqual(notice, main.TrackMapNotice(YEAR, "Dutch Grand Prix", "Zandvoort_2026-08-23", start))

    def test_run_build_with_a_keyless_event_does_not_raise(self):
        record = {"local_path": "x.pdf", "track_map_page": 1}
        with mock.patch.object(main.document_service, "fetch_event_document", return_value=record), \
                mock.patch.object(main.document_service, "record_document") as rec, \
                mock.patch.object(main, "_build_track_map_for_event", mock.AsyncMock()), \
                mock.patch.object(eks, "resolve_event",
                                  return_value={"round_key": "1", "location": "Z", "cache_key": None}):
            asyncio.run(main._run_track_map_build(YEAR, "Dutch Grand Prix"))
        self.assertFalse(rec.call_args.args[3])


class NoUndatedFallbackLeftTest(unittest.TestCase):
    def test_no_zero_or_round_number_prefix_is_built_in_app_code(self):
        base = Path(__file__).resolve().parents[2] / "app"
        for rel in ("main.py", "services/livetiming_fetcher.py"):
            text = (base / rel).read_text()
            with self.subTest(file=rel):
                self.assertNotIn('"0_"', text)
                self.assertNotIn(":02d}_", text)


if __name__ == "__main__":
    unittest.main()
