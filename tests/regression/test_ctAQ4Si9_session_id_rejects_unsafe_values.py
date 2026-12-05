"""Ct aq4 si9 session id rejects unsafe values."""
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

EVENT = "2026-09-06_Monza"

UNSAFE_IDS = {
    "space_dotdot": f"2026_{EVENT}_ ..",
    "dotdot_tab": f"2026_{EVENT}_..\t",
    "spaces_around_dot": f"2026_{EVENT}_ . ",
    "space_dot": f"2026_{EVENT}_ .",
    "dotdot_newline": f"2026_{EVENT}_..\n",
    "dotdot_nbsp": f"2026_{EVENT}_.. ",
    "event_space_dotdot": "2026_ .._Race",
    "event_dotdot_tab": "2026_..\t_Race",
    "backslash_in_session": f"2026_{EVENT}_Ra\\ce",
    "nul_in_session": f"2026_{EVENT}_Ra\0ce",
    "nul_in_event": "2026_Mon\0za_Race",
    "nul_in_year": f"20\x0026_{EVENT}_Race",
    "superscript_two_year": f"²_{EVENT}_Race",
    "arabic_indic_year": f"٣٠٢٦_{EVENT}_Race",
    "fullwidth_year": f"２０２６_{EVENT}_Race",
    "superscript_inside_year": f"20²26_{EVENT}_Race",
}

ROUTE_FAMILIES = {
    "audio": lambda sid: f"/api/v1/livetiming/audio/{sid}",
    "teamradio": lambda sid: f"/api/v1/livetiming/teamradio/{sid}/clip.mp3",
    "analysis_pecking_order": lambda sid: f"/api/v1/livetiming/analysis/pecking_order/{sid}",
    "analysis_pit_loss": lambda sid: f"/api/v1/livetiming/analysis/pit_loss_estimate/{sid}",
}


def _url_id(sid):
    return quote(sid, safe="")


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
        for radio_dir in (self.race / "TeamRadio", self.root / "2026" / EVENT / "TeamRadio",
                          self.root / "2026" / "TeamRadio"):
            radio_dir.mkdir()
            (radio_dir / "clip.mp3").write_bytes(b"x")
        self.manager = SessionManager(cache_dir=str(self.root))


class ParserAndResolverRejectTest(_Base):
    def test_parse_session_id_rejects_unsafe_id(self):
        for label, sid in UNSAFE_IDS.items():
            with self.subTest(case=label):
                try:
                    parsed = eks.parse_session_id(sid)
                except Exception as e:
                    self.fail(f"parse_session_id raised {type(e).__name__}: {e}")
                self.assertIsNone(parsed)

    def test_find_session_path_never_resolves_unsafe_id(self):
        for label, sid in UNSAFE_IDS.items():
            with self.subTest(case=label):
                try:
                    found = self.manager._find_session_path(sid)
                except Exception as e:
                    self.fail(f"_find_session_path raised {type(e).__name__}: {e}")
                self.assertIsNone(found)

    def test_valid_id_still_resolves_control(self):
        self.assertEqual(self.manager._find_session_path(f"2026_{EVENT}_Race"), self.race)


class HttpRoutesRejectTest(_Base):
    def setUp(self):
        super().setUp()
        for target in (livetiming_router.session_manager, stream_router.session_manager):
            p = mock.patch.object(target, "_cache_dir", self.root)
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(app, raise_server_exceptions=False)

    def test_every_http_route_family_answers_session_not_found_for_unsafe_id(self):
        for family, build in ROUTE_FAMILIES.items():
            for label, sid in UNSAFE_IDS.items():
                with self.subTest(route=family, case=label):
                    resp = self.client.get(build(_url_id(sid)))
                    self.assertEqual(resp.status_code, 404, resp.text[:200])
                    self.assertEqual(resp.json().get("detail"), "Session not found")

    def test_valid_id_is_found_control(self):
        resp = self.client.get(ROUTE_FAMILIES["teamradio"](f"2026_{EVENT}_Race"))
        self.assertEqual(resp.status_code, 200)


class WebSocketRejectTest(_Base):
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

    def test_ws_route_sends_session_not_found_error_for_unsafe_id(self):
        for label, sid in UNSAFE_IDS.items():
            with self.subTest(case=label):
                with self.client.websocket_connect("/api/v1/livetiming/ws/" + _url_id(sid)) as ws:
                    msg = ws.receive_json()
                self.assertEqual(msg["topic"], "error", msg)
                self.assertTrue(msg["data"]["message"].startswith("Session not found"), msg)

    def test_ws_route_valid_id_opens_engine_control(self):
        with self.client.websocket_connect(f"/api/v1/livetiming/ws/2026_{EVENT}_Race") as ws:
            msg = ws.receive_json()
        self.assertEqual(msg["topic"], "ENGINE_OPENED")


if __name__ == "__main__":
    unittest.main()
