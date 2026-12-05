"""Capture not stopped by chequered."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import main
from app import settings as settings_store

SID = "sid-singapore-sq"
EVENT = "Singapore Grand Prix"
STYPE = "Sprint Qualifying"
T0 = datetime(2026, 10, 9, 12, 52, 0, tzinfo=timezone.utc)


class _FakeResp:
    def __init__(self, status, payload=None):
        self.status = status
        self._payload = payload or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return self._payload


class _FakeHttpSession:
    def __init__(self, next_session_resp, live_session_resp):
        self._next = next_session_resp
        self._live = live_session_resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url):
        return self._live if "live-session" in url else self._next


class _Clock:
    def __init__(self, start):
        self.now = start


def _fixed_datetime(clock):
    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now if tz is not None else clock.now.replace(tzinfo=None)
    return FixedDatetime


def _fake_settings_get(path, default=None):
    if path.startswith("scheduler."):
        return {
            "serverReadyGraceSeconds": 0,
            "scheduleRefreshIntervalSeconds": 3600,
            "pollDefaultSeconds": 60,
            "pollImminentSeconds": 60,
            "pollNearSeconds": 60,
            "pollErrorRecoverySeconds": 60,
        }.get(path.split(".", 1)[1], default)
    if path.startswith("ntfy."):
        return False
    return default


class CaptureSurvivesChequered(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "session.db"
        conn = sqlite3.connect(self.db_path)
        conn.execute("CREATE TABLE messages (topic TEXT, offset_ms INTEGER, data TEXT)")
        conn.execute("INSERT INTO messages VALUES (?, ?, ?)",
                     ("trackStatus", 1000, json.dumps({"status": "finished"})))
        conn.commit()
        conn.close()

        orig_active = dict(main._active_live_capture)
        self.addCleanup(main._active_live_capture.update, orig_active)
        main._active_live_capture.update(
            {"session_id": SID, "event_name": EVENT, "session_type": STYPE})

        self._orig_captures = dict(main.live_capture._captures)

        def restore():
            main.live_capture._captures.clear()
            main.live_capture._captures.update(self._orig_captures)
        self.addCleanup(restore)
        main.live_capture._captures[SID] = {"cache_path": Path(self.tmp.name)}

    async def _run_monitor(self, live_resp, iterations, step):
        clock = _Clock(T0)
        http = _FakeHttpSession(_FakeResp(404), live_resp)
        sleeps = []

        async def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) > iterations:
                raise asyncio.CancelledError()
            if len(sleeps) > 1:
                clock.now += step

        stop = mock.AsyncMock()
        with mock.patch.object(settings_store, "get", side_effect=_fake_settings_get), \
                mock.patch("aiohttp.ClientSession", return_value=http), \
                mock.patch("asyncio.sleep", side_effect=fake_sleep), \
                mock.patch.object(main, "datetime", _fixed_datetime(clock)), \
                mock.patch.object(main, "radar_capture",
                                  mock.MagicMock(active=False, active_key=None)), \
                mock.patch.object(main, "forecast_capture",
                                  mock.MagicMock(active=False, active_key=None)), \
                mock.patch("app.processing.database.transient_db_path",
                           return_value=self.db_path), \
                mock.patch.object(main.live_capture, "get_status",
                                  return_value={"status": "capturing"}), \
                mock.patch.object(main.live_capture, "start_live",
                                  mock.AsyncMock(return_value=(SID, True))), \
                mock.patch.object(main, "_ensure_track_map_on_demand", mock.AsyncMock()), \
                mock.patch.object(main.live_capture, "stop", stop):
            await main.live_session_monitor()
        return stop, clock

    def _live(self):
        return _FakeResp(200, {"event_name": EVENT, "session_type": STYPE,
                               "location": "Singapore", "session_name": STYPE})

    async def test_capture_is_not_stopped_when_chequered_lasts_beyond_the_old_15_minute_grace(self):
        stop, clock = await self._run_monitor(
            self._live(), iterations=6, step=timedelta(minutes=5))
        self.assertGreaterEqual(clock.now - T0, timedelta(minutes=20))
        stop.assert_not_awaited()
        self.assertEqual(main._active_live_capture["session_id"], SID)

    async def test_capture_is_not_stopped_when_chequered_lasts_hours(self):
        stop, clock = await self._run_monitor(
            self._live(), iterations=5, step=timedelta(hours=1))
        self.assertGreaterEqual(clock.now - T0, timedelta(hours=4))
        stop.assert_not_awaited()
        self.assertEqual(main._active_live_capture["session_id"], SID)


if __name__ == "__main__":
    unittest.main()
