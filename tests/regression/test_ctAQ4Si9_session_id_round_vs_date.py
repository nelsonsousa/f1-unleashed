"""Ct aq4 si9 session id round vs date."""
import asyncio
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from fastapi.testclient import TestClient

from app.main import app
from app.processing import session as session_mod
from app.processing.session import SessionManager
from app.routers import races as races_mod

YEAR = 2026


def _event(name, gp_start, location):
    return {
        "year": YEAR,
        "status": "active",
        "event_name": name,
        "sessions": [
            {"session_type": "Practice 1", "start_utc": gp_start[:8] + "01T10:00:00Z", "location": location},
            {"session_type": "Grand Prix", "start_utc": gp_start, "location": location},
        ],
    }


STORE = {"events": [
    _event("Dutch Grand Prix", "2026-08-30T13:00:00Z", "Zandvoort"),
    _event("Italian Grand Prix", "2026-09-06T13:00:00Z", "Monza"),
    _event("Brazilian Grand Prix", "2026-11-08T17:00:00Z", "São Paulo"),
]}


class _FixtureYearClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(YEAR, 6, 1, 12, 0, tzinfo=tz or timezone.utc)


class _FakeEngine:
    def __init__(self, path, name, session_type, live=False):
        self.path, self.name, self.client_count = path, name, 0
        self._live, self._ever_had_client = live, False

    async def start(self):
        pass

    async def stop(self):
        pass


def _session_id_from_page(client, page, query):
    html = client.get(f"/{page}?{query}").text
    found = re.search(r"sessionId:\s*(null|\"[^\"]*\")", html)
    assert found, "SESSION_CONFIG.sessionId not rendered"
    return None if found.group(1) == "null" else found.group(1).strip('"')


class SessionUrlLiveVsReplayTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        for folder in ("Zandvoort_2026-08-30", "Monza_2026-09-06", "Sao-Paulo_2026-11-08"):
            for ses in ("Practice1", "Qualifying", "Race"):
                (self.root / str(YEAR) / folder / ses).mkdir(parents=True)
        p = mock.patch("app.services.event_key_service._load_calendar_store", return_value=STORE)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(races_mod, "datetime", _FixtureYearClock)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(session_mod, "SessionEngine", _FakeEngine)
        p.start()
        self.addCleanup(p.stop)
        self.manager = SessionManager(cache_dir=str(self.root))
        self.client = TestClient(app)

    def _open(self, page, query):
        sid = _session_id_from_page(self.client, page, query)
        self.assertIsNotNone(sid, f"page gave no session id for {query}")
        return asyncio.run(self.manager.get_or_create(sid, live=True)).path

    def _live_key(self, location):
        return races_mod._event_key_for_location(location)

    def test_replay_form_url_resolves_control(self):
        got = self._open("practice", "year=2026&event=Monza_2026-09-06&session=Practice1")
        self.assertEqual(got, self.root / "2026" / "Monza_2026-09-06" / "Practice1")

    def test_live_form_url_resolves_to_same_folder_as_replay_form(self):
        live = self._open(
            "practice", f"year=2026&event={self._live_key('Monza')}&session={quote('Practice 1')}&mode=live")
        replay = self._open("practice", "year=2026&event=Monza_2026-09-06&session=Practice1")
        self.assertEqual(live, replay)
        self.assertEqual(live, self.root / "2026" / "Monza_2026-09-06" / "Practice1")

    def test_live_form_url_resolves_for_each_session_type(self):
        for page, ses in (("practice", "Practice 1"), ("qualifying", "Qualifying"), ("race", "Race")):
            with self.subTest(session=ses):
                got = self._open(
                    page, f"year=2026&event={self._live_key('Monza')}&session={quote(ses)}&mode=start")
                self.assertEqual(got, self.root / "2026" / "Monza_2026-09-06" / ses.replace(" ", ""))

    def test_live_form_url_resolves_for_location_needing_sanitising(self):
        key = self._live_key("São Paulo")
        self.assertEqual(key, "Sao-Paulo_2026-11-08")
        got = self._open("race", f"year=2026&event={key}&session=Race&mode=live")
        self.assertEqual(got, self.root / "2026" / "Sao-Paulo_2026-11-08" / "Race")

    def test_url_for_unknown_event_still_raises_session_not_found(self):
        sid = _session_id_from_page(self.client, "race", "year=2026&event=Nowhere_2026-01-01&session=Race")
        with self.assertRaisesRegex(ValueError, "Session not found"):
            asyncio.run(self.manager.get_or_create(sid, live=True))


if __name__ == "__main__":
    unittest.main()
