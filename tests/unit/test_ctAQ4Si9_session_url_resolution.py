import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app
from app.processing import session as session_mod
from app.processing.session import SessionManager
from app.routers import livetiming_stream as stream_router
from app.routers import races as races_mod
from app.services import event_key_service as eks
from app.services.livetiming_fetcher import LiveTimingFetcher


class SessionIdFunctionsTest(unittest.TestCase):
    def test_session_id_joins_year_event_and_session(self):
        self.assertEqual(eks.session_id(2026, "2026-09-06_Monza", "Practice1"), "2026_2026-09-06_Monza_Practice1")

    def test_session_id_strips_whitespace_from_session(self):
        self.assertEqual(eks.session_id("2026", "2026-09-06_Monza", "Sprint Qualifying"),
                         "2026_2026-09-06_Monza_SprintQualifying")

    def test_session_id_rejects_non_numeric_year(self):
        self.assertIsNone(eks.session_id("abcd", "2026-09-06_Monza", "Race"))

    def test_session_id_rejects_empty_or_unsafe_parts(self):
        for event, session in (("", "Race"), ("2026-09-06_Monza", ""), ("..", "Race"),
                               ("a/b", "Race"), ("2026-09-06_Monza", "a\\b"), ("x", "."),
                               ("x\0y", "Race")):
            with self.subTest(event=event, session=session):
                self.assertIsNone(eks.session_id(2026, event, session))

    def test_session_id_prefix_is_year_and_event_with_trailing_separator(self):
        self.assertEqual(eks.session_id_prefix(2026, "2026-09-06_Monza"), "2026_2026-09-06_Monza_")

    def test_parse_round_trips_session_id(self):
        sid = eks.session_id(2026, "2026-09-06_Monza", "Practice1")
        self.assertEqual(eks.parse_session_id(sid), (2026, "2026-09-06_Monza", "Practice1"))

    def test_parse_accepts_legacy_numbered_event_folder(self):
        self.assertEqual(eks.parse_session_id("2026_01_Melbourne_Race"), (2026, "01_Melbourne", "Race"))

    def test_parse_rejects_malformed_values(self):
        for value in (None, "", "2026", "2026_Race", "abcd_x_Race", "2026__Race", "2026_x_",
                      "2026_a/b_Race", "2026_.._Race", "2026_x_..",
                      "2026_x_ ..", "2026_x_..\t", "2026_x_ .", "2026_ .._Race", "٣٠٢٦_x_Race"):
            with self.subTest(value=value):
                self.assertIsNone(eks.parse_session_id(value))


class _FakeEngine:
    def __init__(self, path, name, session_type, live=False):
        self.path, self.name, self.client_count = path, name, 0
        self._live, self._ever_had_client = live, False
        self.messages = []

    async def start(self):
        pass

    async def stop(self):
        pass

    async def _broadcast(self, message):
        self.messages.append(message)


class SessionManagerResolutionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.race = self.root / "2026" / "2026-09-06_Monza" / "Race"
        self.race.mkdir(parents=True)
        self.manager = SessionManager(cache_dir=str(self.root))

    def test_finds_session_directory_from_id(self):
        self.assertEqual(self.manager._find_session_path("2026_2026-09-06_Monza_Race"), self.race)

    def test_missing_session_directory_is_none(self):
        self.assertIsNone(self.manager._find_session_path("2026_2026-09-06_Monza_Practice1"))

    def test_unparseable_id_is_none(self):
        self.assertIsNone(self.manager._find_session_path("garbage"))

    def test_traversal_in_id_is_refused(self):
        self.assertIsNone(self.manager._find_session_path("2026_../../etc_passwd"))
        self.assertIsNone(self.manager._find_session_path("../outside"))
        self.assertIsNone(self.manager._find_session_path("2026_x_ .."))

    def test_legacy_flat_directory_is_found(self):
        flat = self.root / "flat_session"
        flat.mkdir()
        (flat / "live.jsonl").write_text("{}\n")
        self.assertEqual(self.manager._find_session_path("flat_session"), flat.resolve())

    def test_legacy_flat_directory_without_a_capture_is_not_a_session(self):
        (self.root / "flat_session").mkdir()
        self.assertIsNone(self.manager._find_session_path("flat_session"))

    def test_broadcast_reaches_only_engines_of_that_event(self):
        monza = _FakeEngine(self.race, "2026_2026-09-06_Monza_Race", "race")
        other = _FakeEngine(self.race, "2026_2026-08-30_Zandvoort_Race", "race")
        self.manager._engines = {monza.name: monza, other.name: other}
        asyncio.run(self.manager.broadcast_for_event(2026, "2026-09-06_Monza", {"x": 1}))
        self.assertEqual(monza.messages, [{"x": 1}])
        self.assertEqual(other.messages, [])


class PageRouteTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def _sid(self, query):
        html = self.client.get(f"/race?{query}").text
        return html.split("sessionId:")[1].split(",")[0].strip()

    def test_year_event_session_params_render_the_session_id(self):
        self.assertEqual(self._sid("year=2026&event=2026-09-06_Monza&session=Race&mode=live"),
                         '"2026_2026-09-06_Monza_Race"')

    def test_old_session_param_is_not_a_session(self):
        self.assertEqual(self._sid("session=2026_2026-09-06_Monza_Race"), "null")

    def test_missing_part_renders_no_session(self):
        self.assertEqual(self._sid("year=2026&event=2026-09-06_Monza"), "null")
        self.assertEqual(self._sid("event=2026-09-06_Monza&session=Race"), "null")

    def test_unsafe_event_renders_no_session(self):
        self.assertEqual(self._sid("year=2026&event=..&session=Race"), "null")


class TrackMapTriggerTest(unittest.TestCase):
    def test_unparseable_name_triggers_nothing(self):
        with mock.patch.object(stream_router.asyncio, "create_task") as ct:
            stream_router._trigger_track_map_on_demand("garbage")
        ct.assert_not_called()

    def test_unknown_event_triggers_nothing(self):
        with mock.patch.object(eks, "resolve_event_name_for_cache_key", return_value=None), \
             mock.patch.object(stream_router.asyncio, "create_task") as ct:
            stream_router._trigger_track_map_on_demand("2026_2026-09-06_Monza_Race")
        ct.assert_not_called()

    def test_known_event_schedules_build_with_its_cache_key(self):
        from app import main as app_main
        with mock.patch.object(eks, "resolve_event_name_for_cache_key",
                               return_value="Italian Grand Prix") as resolve, \
             mock.patch.object(app_main, "_ensure_track_map_on_demand", mock.Mock(return_value="coro")) as ensure, \
             mock.patch.object(stream_router.asyncio, "create_task") as ct:
            stream_router._trigger_track_map_on_demand("2026_2026-09-06_Monza_Race")
        resolve.assert_called_once_with(2026, "2026-09-06_Monza")
        ensure.assert_called_once_with(2026, "Italian Grand Prix", "2026-09-06_Monza")
        ct.assert_called_once_with("coro")


class LiveEventKeyTest(unittest.TestCase):
    def test_resolved_location_gives_calendar_cache_key(self):
        with mock.patch.object(eks, "ensure_live_event_folder",
                               return_value={"cache_key": "2026-09-06_Monza"}):
            self.assertEqual(races_mod._event_key_for_location("Monza"), "2026-09-06_Monza")

    def test_unresolved_location_has_no_live_event_key(self):
        with mock.patch.object(eks, "ensure_live_event_folder", return_value=None):
            self.assertIsNone(races_mod._event_key_for_location("São Paulo"))

    def test_resolver_failure_has_no_live_event_key(self):
        with mock.patch.object(eks, "ensure_live_event_folder", side_effect=RuntimeError("boom")):
            self.assertIsNone(races_mod._event_key_for_location("Monza"))


class ScheduleCarriesCacheKeyTest(unittest.TestCase):
    def _schedule(self, round_keys):
        import pandas as pd
        frame = pd.DataFrame([{
            "EventName": "Italian Grand Prix", "RoundNumber": 14, "Country": "Italy",
            "Location": "Monza", "EventDate": "2026-09-06", "EventFormat": "conventional",
            "Session1": "Practice 1", "Session1DateUtc": pd.Timestamp("2026-09-04T10:00:00"),
        }])
        with mock.patch.object(races_mod, "get_event_schedule", return_value=frame), \
             mock.patch.object(races_mod, "resolve_round_keys", return_value=round_keys):
            return races_mod.get_schedule(2026)["events"][0]

    def test_event_carries_calendar_cache_key(self):
        ev = self._schedule({"Italian Grand Prix": {"round_key": "14", "cache_key": "2026-09-06_Monza"}})
        self.assertEqual(ev["cache_key"], "2026-09-06_Monza")

    def test_event_missing_from_calendar_has_no_cache_key(self):
        ev = self._schedule({})
        self.assertIsNone(ev["cache_key"])
        self.assertEqual(ev["round"], "14")


class CachedListingCarriesEventTest(unittest.TestCase):
    def test_cached_session_entry_has_event_folder_and_resolvable_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            session_dir = Path(tmp) / "2026" / "2026-09-06_Monza" / "Race"
            session_dir.mkdir(parents=True)
            (session_dir / "live.jsonl").write_text("{}\n")
            fetcher = LiveTimingFetcher(cache_dir=tmp)
            (entry,) = fetcher.get_cached_sessions()
            self.assertEqual(entry["event"], "2026-09-06_Monza")
            self.assertEqual(entry["session"], "Race")
            self.assertEqual(entry["year"], "2026")
            self.assertEqual(entry["name"], eks.session_id(2026, entry["event"], entry["session"]))
            self.assertEqual(fetcher.find_cached_session_path(entry["name"]), session_dir)



class CachedEndpointCarriesEventTest(unittest.TestCase):
    def test_cached_endpoint_exposes_event_folder_to_the_client(self):
        entry = {"name": "2026_2026-09-06_Monza_Race", "path": "/x", "year": "2026",
                 "event": "2026-09-06_Monza", "session": "Race"}
        with mock.patch("app.routers.livetiming.livetiming_fetcher.get_cached_sessions", return_value=[entry]):
            body = TestClient(app).get("/api/v1/livetiming/cached").json()
        self.assertEqual(body[0]["event"], "2026-09-06_Monza")
        self.assertEqual(body[0]["session"], "Race")


if __name__ == "__main__":
    unittest.main()
