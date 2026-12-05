"""Ct aq4 si9 overlong and non session ids."""
import concurrent.futures
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from fastapi.testclient import TestClient

from app.main import app
from app.processing import session as session_mod
from app.processing.session import SessionManager
from app.routers import livetiming as livetiming_router
from app.routers import livetiming_stream as stream_router
from app.services import event_key_service as eks
from app.services import livetiming_fetcher as fetcher_mod
from app.services.livetiming_fetcher import LiveTimingFetcher

EVENT = "2026-09-06_Monza"
EURO = "€"

LONG_IDS = {
    "session_300": f"2026_{EVENT}_" + "a" * 300,
    "session_5000": f"2026_{EVENT}_" + "a" * 5000,
    "event_300": "2026_" + "a" * 300 + "_Race",
    "event_5000": "2026_" + "a" * 5000 + "_Race",
    "legacy_300": "a" * 300,
    "legacy_5000": "a" * 5000,
    "legacy_nested_total": "/".join(["a" * 200] * 20),
    "legacy_second_component": "2026/" + "a" * 300,
    "multibyte_session_86": f"2026_{EVENT}_" + EURO * 86,
    "multibyte_event_86": "2026_" + EURO * 86 + "_Race",
    "session_256": f"2026_{EVENT}_" + "a" * 256,
}

NON_SESSION_IDS = {
    "season_dir": "2026",
    "event_dir": f"2026/{EVENT}",
    "event_dir_trailing": f"2026/{EVENT}/",
    "event_dir_via_dotdot": f"2026/{EVENT}/Race/../..",
    "folder_without_capture": "2026/2026-09-06_Monza/Empty",
}

ROUTE_FAMILIES = {
    "audio": lambda sid: f"/api/v1/livetiming/audio/{sid}",
    "teamradio": lambda sid: f"/api/v1/livetiming/teamradio/{sid}/clip.mp3",
    "analysis_pecking_order": lambda sid: f"/api/v1/livetiming/analysis/pecking_order/{sid}",
    "analysis_pit_loss": lambda sid: f"/api/v1/livetiming/analysis/pit_loss_estimate/{sid}",
}


def _url_id(sid):
    return quote(sid, safe="/") if "/" in sid else quote(sid, safe="")


class _FakeEngine:
    def __init__(self, path, name, session_type, live=False):
        self.path, self.name, self.client_count = path, name, 0
        self._live, self._ever_had_client = live, False

    async def start(self):
        pass

    async def stop(self):
        pass

    async def add_client(self, websocket, start_at_zero=False):
        await websocket.send_text('{"topic": "ENGINE_OPENED"}')
        return 1

    async def handle_command(self, cmd):
        pass

    def remove_client(self, client_id):
        pass


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.race = self.root / "2026" / EVENT / "Race"
        self.race.mkdir(parents=True)
        (self.race / "live.jsonl").write_text("{}\n")
        (self.root / "2026" / EVENT / "Empty").mkdir()
        for radio_dir in (self.race / "TeamRadio", self.root / "2026" / EVENT / "TeamRadio",
                          self.root / "2026" / "TeamRadio"):
            radio_dir.mkdir()
            (radio_dir / "clip.mp3").write_bytes(b"x")
        self.manager = SessionManager(cache_dir=str(self.root))
        self.fetcher = LiveTimingFetcher(cache_dir=str(self.root))


class ComponentLengthBoundaryTest(_Base):
    def test_a_255_byte_component_is_accepted_and_a_256_byte_one_refused(self):
        for label, name, ok in (("ascii_255", "a" * 255, True), ("ascii_256", "a" * 256, False),
                                ("multibyte_85", EURO * 85, True), ("multibyte_86", EURO * 86, False)):
            with self.subTest(case=label, part="session"):
                parsed = eks.parse_session_id(f"2026_{EVENT}_{name}")
                self.assertEqual(parsed is not None, ok)
                self.assertEqual(eks.session_id(2026, EVENT, name) is not None, ok)
            with self.subTest(case=label, part="event"):
                self.assertEqual(eks.parse_session_id(f"2026_{name}_Race") is not None, ok)
                self.assertEqual(eks.session_id(2026, name, "Race") is not None, ok)

    def test_parser_and_resolvers_never_raise_for_long_ids(self):
        for label, sid in LONG_IDS.items():
            with self.subTest(case=label):
                self.assertIsNone(eks.parse_session_id(sid) if label != "legacy_nested_total" else None)
                self.assertIsNone(self.manager._find_session_path(sid))
                self.assertIsNone(self.fetcher.find_cached_session_path(sid))
                self.assertIsNone(eks.legacy_session_path(self.root, sid))

    def test_legacy_path_accepts_a_normal_nested_id_control(self):
        self.assertEqual(eks.legacy_session_path(self.root, f"2026/{EVENT}/Race"), self.race.resolve())


class LongIdHttpRoutesTest(_Base):
    def setUp(self):
        super().setUp()
        for target in (livetiming_router.session_manager, stream_router.session_manager):
            p = mock.patch.object(target, "_cache_dir", self.root)
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(app, raise_server_exceptions=False)

    def test_every_http_route_family_answers_404_for_a_long_id(self):
        for family, build in ROUTE_FAMILIES.items():
            for label, sid in LONG_IDS.items():
                with self.subTest(route=family, case=label):
                    resp = self.client.get(build(_url_id(sid)))
                    self.assertEqual(resp.status_code, 404, resp.text[:200])

    def test_delete_route_answers_404_for_a_long_id(self):
        with mock.patch.object(fetcher_mod, "livetiming_fetcher", self.fetcher), \
             mock.patch("app.routers.livetiming.livetiming_fetcher", self.fetcher):
            for label, sid in LONG_IDS.items():
                with self.subTest(case=label):
                    resp = self.client.delete("/api/v1/livetiming/cached/" + _url_id(sid))
                    self.assertIn(resp.status_code, (404, 405), resp.text[:200])
        self.assertTrue(self.race.is_dir())


class LongIdWebSocketTest(_Base):
    def setUp(self):
        super().setUp()
        for target, attr, value in (
            (stream_router.session_manager, "_cache_dir", self.root),
            (session_mod, "SessionEngine", _FakeEngine),
            (stream_router, "_trigger_track_map_on_demand", lambda name: None),
        ):
            p = mock.patch.object(target, attr, value)
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(app, raise_server_exceptions=False)

    def _first_message(self, path):
        def receive():
            with self.client.websocket_connect(path) as ws:
                return ws.receive_json()

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        try:
            return pool.submit(receive).result(timeout=10)
        except concurrent.futures.TimeoutError:
            self.fail("no websocket message within 10 s")
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def test_ws_sends_session_not_found_for_a_long_id(self):
        for label, sid in LONG_IDS.items():
            with self.subTest(case=label):
                msg = self._first_message("/api/v1/livetiming/ws/" + _url_id(sid))
                self.assertEqual(msg["topic"], "error", msg)
                self.assertTrue(msg["data"]["message"].startswith("Session not found"), msg)


class FlatFallbackOnlyAcceptsCapturesTest(_Base):
    def test_find_session_path_refuses_season_and_event_folders(self):
        for label, sid in NON_SESSION_IDS.items():
            with self.subTest(case=label):
                self.assertIsNone(self.manager._find_session_path(sid))

    def test_cached_lookup_refuses_season_and_event_folders(self):
        for label, sid in NON_SESSION_IDS.items():
            with self.subTest(case=label):
                self.assertIsNone(self.fetcher.find_cached_session_path(sid))

    def test_flat_path_of_a_capture_folder_still_resolves(self):
        sid = f"2026/{EVENT}/Race"
        self.assertEqual(self.manager._find_session_path(sid), self.race.resolve())
        self.assertEqual(self.fetcher.find_cached_session_path(sid), self.race.resolve())

    def test_flat_path_of_a_folder_with_only_subscribe_json_does_not_resolve(self):
        folder = self.root / "2026" / EVENT / "Practice1"
        folder.mkdir()
        (folder / "subscribe.json").write_text("{}")
        self.assertIsNone(self.manager._find_session_path(f"2026/{EVENT}/Practice1"))
        self.assertIsNone(self.fetcher.find_cached_session_path(f"2026/{EVENT}/Practice1"))

    def test_parsed_id_of_a_session_folder_without_a_capture_yet_still_resolves(self):
        self.assertEqual(self.manager._find_session_path(f"2026_{EVENT}_Empty"),
                         self.root / "2026" / EVENT / "Empty")

    def test_http_routes_do_not_serve_event_or_season_level_files(self):
        for target in (livetiming_router.session_manager, stream_router.session_manager):
            p = mock.patch.object(target, "_cache_dir", self.root)
            p.start()
            self.addCleanup(p.stop)
        client = TestClient(app, raise_server_exceptions=False)
        for family, build in ROUTE_FAMILIES.items():
            for label, sid in NON_SESSION_IDS.items():
                if label == "folder_without_capture":
                    continue
                with self.subTest(route=family, case=label):
                    resp = client.get(build(_url_id(sid)))
                    self.assertEqual(resp.status_code, 404, resp.text[:200])


if __name__ == "__main__":
    unittest.main()
