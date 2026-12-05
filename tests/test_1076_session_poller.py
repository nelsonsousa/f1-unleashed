import asyncio
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import pandas as pd
from fastapi.testclient import TestClient

from app.main import app
from app.services import session_poller as sp

START = datetime(2026, 11, 8, 15, 0, 0)
END = START + timedelta(hours=1)


STREAM = {"stream_key": 100, "stream_name": "Practice 1", "stream_type": "Practice"}


def info(start=START, end=END, name="Race"):
    return {"event_name": "Test GP", "session_name": name, "session_type": name,
            "location": "Sakhir", "country": "Bahrain", "start": start, "end": end}


class WindowState(unittest.TestCase):
    def test_before_start_minus_one_hour(self):
        self.assertEqual(sp.window_state(START - timedelta(hours=1, seconds=1), START, END), "before")

    def test_opens_exactly_one_hour_before_start(self):
        self.assertEqual(sp.window_state(START - timedelta(hours=1), START, END), "inside")

    def test_inside_during_session(self):
        self.assertEqual(sp.window_state(START + timedelta(minutes=30), START, END), "inside")

    def test_still_inside_exactly_one_hour_after_end(self):
        self.assertEqual(sp.window_state(END + timedelta(hours=1), START, END), "inside")

    def test_after_end_plus_one_hour(self):
        self.assertEqual(sp.window_state(END + timedelta(hours=1, seconds=1), START, END), "after")

    def test_constants(self):
        self.assertEqual((sp.RETRY_FIRST_S, sp.RETRY_REPEAT_S), (1, 60))
        self.assertEqual(sp.POLL_LEAD, timedelta(hours=1))
        self.assertEqual(sp.POLL_TAIL, timedelta(hours=1))

    def test_per_type_lead_constants_are_gone(self):
        self.assertFalse(hasattr(sp, "POLL_LEAD_BY_SESSION"))
        self.assertFalse(hasattr(sp, "POLL_LEAD_SHORT"))


def schedule_df(rows):
    out = []
    for name, start in rows:
        out.append({"EventName": "Test GP", "Location": "Sakhir", "Country": "Bahrain",
                    "Session1": name, "Session1DateUtc": start, "Session1Date": None})
    return pd.DataFrame(out)


class CalendarSessions(unittest.TestCase):
    def ends(self, names):
        rows = [(n, "2026-11-08T15:00:00Z") for n in names]
        with mock.patch.object(sp, "get_event_schedule", return_value=schedule_df(rows)):
            return {s["session_name"]: s["end"] - s["start"] for s in sp.calendar_sessions(START)}

    def test_expected_durations_by_session_name(self):
        got = self.ends(["FP1", "FP2", "FP3", "Qualifying", "Sprint Qualifying", "Sprint", "Grand Prix"])
        m = timedelta
        self.assertEqual(got, {"FP1": m(minutes=60), "FP2": m(minutes=60), "FP3": m(minutes=60),
                               "Qualifying": m(minutes=60), "Sprint Qualifying": m(minutes=45),
                               "Sprint": m(minutes=30), "Grand Prix": m(minutes=120)})

    def test_calendar_dtend_is_ignored(self):
        df = schedule_df([("Grand Prix", "2026-11-08T15:00:00Z")])
        df["Session1EndUtc"] = "2026-11-08T15:10:00Z"
        with mock.patch.object(sp, "get_event_schedule", return_value=df):
            out = sp.calendar_sessions(START)
        self.assertEqual(out[0]["end"], START + timedelta(minutes=120))

    def test_unknown_name_falls_back_to_60_minutes_with_a_warning(self):
        sp.logger.disabled = False
        with self.assertLogs(sp.logger, level="WARNING") as logs:
            got = self.ends(["Mystery"])
        self.assertEqual(got["Mystery"], timedelta(minutes=60))
        self.assertIn("Mystery", logs.output[0])

class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        sp.next_attempt_at[0] = None
        sp.clear_active()
        self.addCleanup(sp.clear_active)
        self.addCleanup(lambda: sp.next_attempt_at.__setitem__(0, None))
        self.hooks = []
        p = mock.patch.object(sp, "start_hooks", self.hooks)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(sp, "CONNECT_WAIT_S", 0.2)
        p.start()
        self.addCleanup(p.stop)

    def patch_capture(self, started=True):
        p1 = mock.patch.object(sp.event_key_service, "ensure_live_event_folder",
                               return_value={"cache_key": "2026_01_sakhir", "event_name": "Test GP",
                                             "session": "Practice1"})
        p2 = mock.patch.object(sp.live_capture, "start_live",
                               new=mock.AsyncMock(return_value=("abc12345", started)))
        p1.start(); self.start_live = p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def patch_state(self, connected=True, session_live=False):
        p = mock.patch.object(sp.live_capture, "signalr_state",
                              return_value={"connected": connected, "session_live": session_live})
        p.start()
        self.addCleanup(p.stop)


class RegistryFolder(Base):
    def test_calendar_names_resolve_to_registry_folder_names(self):
        from app.services.event_key_service import canonical_session_name as c
        self.assertEqual([c(n) for n in ("FP1", "FP2", "FP3", "Qualifying", "Sprint Qualifying", "Sprint", "Grand Prix")],
                         ["Practice1", "Practice2", "Practice3", "Qualifying", "SprintQualifying", "Sprint", "Race"])

    def test_page_follows_the_type(self):
        self.assertEqual([sp.page_for(t) for t in ("Practice", "Qualifying", "Race", "Sprint", "")],
                         ["practice", "qualifying", "race", "race", "practice"])


class Endpoints(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        sp.clear_active()
        self.addCleanup(sp.clear_active)

    def test_check_now_rejects_get(self):
        self.assertIn(self.client.get("/api/v1/schedule/check-now").status_code, (405, 422))

    def test_live_session_endpoint_is_gone(self):
        self.assertIn(self.client.get("/api/v1/schedule/live-session").status_code, (404, 422))

    def test_live_capture_204_when_idle(self):
        self.assertEqual(self.client.get("/api/v1/schedule/live-capture").status_code, 204)

    def test_live_capture_204_when_connected_but_watching_the_previous_session(self):
        sp.active_capture.update({"session_id": "x", "info": {"session_name": "Race"}})
        with mock.patch.object(sp.live_capture, "is_signalr_connected", return_value=False):
            self.assertEqual(self.client.get("/api/v1/schedule/live-capture").status_code, 204)

    def test_live_capture_returns_info_with_type_and_page_from_the_stream(self):
        sp.active_capture.update({"session_id": "x", "info": {
            "is_live": True, "event_name": "Test GP", "session_name": "Practice 1",
            "location": "Sakhir", "cache_key": "k"}})
        with mock.patch.object(sp.live_capture, "is_signalr_connected", return_value=True), \
                mock.patch.object(sp.live_capture, "get_session_type", return_value="Qualifying"):
            r = self.client.get("/api/v1/schedule/live-capture")
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["session_type"], r.json()["page"], r.json()["cache_key"]),
                         ("Qualifying", "qualifying", "k"))


if __name__ == "__main__":
    unittest.main()
