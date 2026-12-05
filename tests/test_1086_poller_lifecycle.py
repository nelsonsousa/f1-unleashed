"""1086 poller lifecycle."""

import importlib.util
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.services import live_capture
from app.services import session_poller as sp

SESSION_INFO = {
    "Meeting": {"Key": 1300, "Name": "Australian Grand Prix", "Location": "Melbourne",
                "Country": {"Key": 5, "Code": "AUS", "Name": "Australia"},
                "Circuit": {"Key": 10, "ShortName": "Melbourne"}},
    "ArchiveStatus": {"Status": "Generating"},
    "Key": 13001, "Type": "Race", "Name": "Race",
    "StartDate": "2031-03-15T01:00:00", "EndDate": "2031-03-15T03:00:00", "GmtOffset": "11:00:00",
    "Path": "2031/2031-03-15_Australian_Grand_Prix/2031-03-15_Race/",
}
UTC_START_DATE = "2031-03-14"
START = datetime(2031, 3, 14, 14, 0, 0)
END = START + timedelta(hours=2)

GENERATING = {"status": "Generating", "session_info": SESSION_INFO}
COMPLETE = {"status": "Complete", "session_info": {**SESSION_INFO, "ArchiveStatus": {"Status": "Complete"}}}


def calendar_race(start=START, end=END):
    return {"event_name": "Australian Grand Prix", "session_name": "Race", "session_type": "Race",
            "location": "Melbourne", "country": "Australia", "start": start, "end": end}


def load_fresh_poller():
    """Load fresh poller."""
    spec = importlib.util.spec_from_file_location("sp_fresh_1086", sp.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def keep_alive_of(call):
    if "keep_alive" in call.kwargs:
        return call.kwargs["keep_alive"]
    return call.args[0] if call.args else None


class FolderSpies:
    def __init__(self):
        self.calls = []

    def _make(self, name):
        def spy(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return {"cache_key": "2031_03_melbourne", "event_name": "Australian Grand Prix", "session": "Race"}
        return spy


class Env(unittest.IsolatedAsyncioTestCase):
    """Env."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name)
        self.sp = load_fresh_poller()
        self.folders = FolderSpies()
        self.patch(config, "CACHE_DIR", self.cache)
        self.patch(self.sp.event_key_service, "ensure_live_event_folder", self.folders._make("live"))
        self.patch(self.sp.event_key_service, "ensure_event_folder", self.folders._make("event"))
        self.start_live = self.patch(self.sp.live_capture, "start_live",
                                     mock.AsyncMock(return_value=("abc12345", True)))
        self.forecast_start = self.patch(live_capture.forecast_capture, "start")
        self.radar_start = self.patch(live_capture.radar_capture, "start")
        self.probe = self.patch(self.sp, "probe_archive", mock.AsyncMock(return_value=COMPLETE), create=True)
        self.patch(self.sp, "calendar_sessions", lambda now: [calendar_race()])
        self.set_connected(False)

    def patch(self, target, name, new=None, **kw):
        p = mock.patch.object(target, name, **({"new": new} if new is not None else {}), **kw)
        started = p.start()
        self.addCleanup(p.stop)
        return started

    def set_connected(self, connected, session_live=False):
        self.patch(self.sp.live_capture, "signalr_state",
                   mock.Mock(return_value={"connected": connected, "session_live": session_live}))

    def disk(self):
        return sorted(str(p.relative_to(self.cache)) for p in self.cache.rglob("*"))

    def assert_nothing_created(self):
        self.assertEqual(self.folders.calls, [], "a cache folder was resolved/created")
        self.start_live.assert_not_awaited()
        self.forecast_start.assert_not_called()
        self.radar_start.assert_not_called()
        self.assertIsNone(self.sp.active_capture["session_id"])

    def assert_folder_resolved_from_session_info(self):
        self.assertTrue(self.folders.calls, "no cache folder was resolved")
        for name, args, kwargs in self.folders.calls:
            year = args[0] if args else kwargs.get("year")
            self.assertEqual(year, 2031, "year must come from SessionInfo, not the call time")
            self.assertEqual(kwargs.get("session"), "Race", "session must come from SessionInfo.Name")
            self.assertIn(kwargs.get("date"), (None, UTC_START_DATE),
                          "date must be the UTC scheduled start date (D4), not call time or local date")
            moment = kwargs.get("now")
            if moment is not None:
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=timezone.utc)
                self.assertEqual(moment.astimezone(timezone.utc).date().isoformat(), UTC_START_DATE)


class CheckNow(Env):
    def setUp(self):
        super().setUp()
        self.patch(self.sp, "calendar_sessions",
                   lambda now: [calendar_race(start=now + timedelta(minutes=30), end=now + timedelta(minutes=150))])

    async def test_ac1_complete_creates_nothing_and_reports_no_session(self):
        stale = self.cache / "2026" / "Sao-Paulo_2026-11-08" / "Qualifying"
        stale.mkdir(parents=True)
        (stale / ".live").touch()
        before = self.disk()
        self.patch(self.sp, "calendar_sessions",
                   lambda now: [calendar_race(start=now + timedelta(minutes=30), end=now + timedelta(minutes=150))])
        r = await self.sp.check_now()
        self.assertFalse(r["capturing"])
        self.assertFalse(r["available"])
        self.assertTrue(r["reason"])
        self.probe.assert_awaited_once()
        self.assert_nothing_created()
        self.assertEqual(self.disk(), before, "check-now with Complete touched the cache")

    async def test_ac5_check_now_uses_keep_alive_false(self):
        await self.sp.check_now()
        self.assertIs(keep_alive_of(self.probe.await_args), False)

    async def test_ac1_unreachable_probe_creates_nothing(self):
        self.probe.return_value = {"status": None, "session_info": None}
        r = await self.sp.check_now()
        self.probe.assert_awaited_once()
        self.assertFalse(r["capturing"])
        self.assert_nothing_created()

    async def test_ac1_probe_exception_creates_nothing(self):
        self.probe.side_effect = RuntimeError("negotiate failed")
        r = await self.sp.check_now()
        self.assertFalse(r["capturing"])
        self.assert_nothing_created()

    async def test_ac2_generating_records_into_the_folder_resolved_from_session_info(self):
        self.patch(self.sp, "calendar_sessions", lambda now: [
            {**calendar_race(), "session_name": "Qualifying", "session_type": "Qualifying"}])
        self.probe.return_value = GENERATING
        r = await self.sp.check_now()
        self.assertTrue(r["capturing"])
        self.start_live.assert_awaited_once()
        kw = self.start_live.await_args.kwargs
        self.assertEqual((kw["year"], kw["cache_key"], kw["session_name"]), (2031, "2031_03_melbourne", "Race"))
        self.assert_folder_resolved_from_session_info()
        self.assertEqual(self.sp.active_capture["session_id"], "abc12345")

    async def test_ac2_folder_resolved_only_after_the_probe_answered(self):
        order = []
        self.probe.side_effect = lambda *a, **k: (order.append("probe"), GENERATING)[1]
        self.folders.calls = order
        await self.sp.check_now()
        self.assertEqual(order[0], "probe")

    async def test_r21_check_now_does_not_probe_when_already_connected(self):
        self.set_connected(True)
        await self.sp.check_now()
        self.probe.assert_not_awaited()
        self.start_live.assert_not_awaited()
        self.assertEqual(self.folders.calls, [])

    async def test_r21_check_now_with_a_running_capture_reports_it_and_does_not_probe(self):
        self.sp.active_capture.update({"session_id": "x", "info": {"key": "k"}})
        self.set_connected(True, session_live=True)
        r = await self.sp.check_now()
        self.assertTrue(r["capturing"])
        self.probe.assert_not_awaited()
        self.start_live.assert_not_awaited()


class Scenario7Nov(unittest.TestCase):
    """Scenario7 nov."""

    def setUp(self):
        self.client = TestClient(app)
        sp.clear_active()
        self.addCleanup(sp.clear_active)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_ac9_check_now_after_qualifying_creates_no_race_folder_or_capture(self):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        quali = {**calendar_race(start=now - timedelta(hours=3), end=now - timedelta(hours=2)),
                 "event_name": "Test Grand Prix", "session_name": "Qualifying", "session_type": "Qualifying"}
        race = {**calendar_race(start=now + timedelta(hours=24), end=now + timedelta(hours=26)),
                "event_name": "Test Grand Prix"}
        spies = FolderSpies()
        patches = [
            mock.patch.object(sp, "calendar_sessions", lambda n: [quali, race]),
            mock.patch.object(sp, "probe_archive", new=mock.AsyncMock(return_value=COMPLETE), create=True),
            mock.patch.object(sp.event_key_service, "ensure_live_event_folder", spies._make("live")),
            mock.patch.object(sp.event_key_service, "ensure_event_folder", spies._make("event")),
            mock.patch.object(sp.live_capture, "start_live", new=mock.AsyncMock(return_value=("zz", True))),
            mock.patch.object(sp.live_capture, "signalr_state",
                              return_value={"connected": False, "session_live": False}),
            mock.patch.object(config, "CACHE_DIR", Path(self.tmp.name)),
        ]
        started = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        r = self.client.post("/api/v1/schedule/check-now")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["capturing"])
        self.assertEqual(spies.calls, [], "a Race folder was resolved 24 h early")
        started[4].assert_not_awaited()
        self.assertEqual(list(Path(self.tmp.name).rglob("*")), [])
        self.assertIsNone(sp.active_capture["session_id"])


class ServerStartAndSchedule(Env):
    INSIDE = START - timedelta(minutes=30)
    OUTSIDE = START - timedelta(hours=5)

    async def test_ac4_server_start_performs_exactly_one_check_outside_the_window(self):
        await self.sp.tick(self.OUTSIDE)
        await self.sp.tick(self.OUTSIDE + timedelta(seconds=60))
        await self.sp.tick(self.OUTSIDE + timedelta(minutes=20))
        self.assertEqual(self.probe.await_count, 1)

    async def test_ac4_server_start_inside_the_window_is_one_check_not_two(self):
        await self.sp.tick(self.INSIDE)
        await self.sp.tick(self.INSIDE + timedelta(seconds=60))
        self.assertEqual(self.probe.await_count, 1)

    async def test_d1_server_start_keep_alive_true_inside_window_false_outside(self):
        await self.sp.tick(self.INSIDE)
        self.assertIs(keep_alive_of(self.probe.await_args), True)
        self.probe.reset_mock()
        fresh = load_fresh_poller()
        with mock.patch.object(fresh, "probe_archive", new=self.probe, create=True), \
                mock.patch.object(fresh, "calendar_sessions", lambda now: [calendar_race()]):
            await fresh.tick(self.OUTSIDE)
        self.assertIs(keep_alive_of(self.probe.await_args), False)

    async def test_ac3_scheduled_check_every_15_minutes_inside_the_window_with_keep_alive(self):
        t0 = self.INSIDE
        await self.sp.tick(t0)
        self.probe.reset_mock()
        await self.sp.tick(t0 + timedelta(minutes=14, seconds=59))
        self.probe.assert_not_awaited()
        await self.sp.tick(t0 + timedelta(minutes=15))
        self.assertEqual(self.probe.await_count, 1)
        self.assertIs(keep_alive_of(self.probe.await_args), True)
        await self.sp.tick(t0 + timedelta(minutes=29))
        self.assertEqual(self.probe.await_count, 1)
        await self.sp.tick(t0 + timedelta(minutes=30))
        self.assertEqual(self.probe.await_count, 2)

    async def test_ac3_no_scheduled_check_outside_the_window(self):
        await self.sp.tick(self.OUTSIDE)
        self.assertEqual(self.probe.await_count, 1, "no server-start check was made")
        self.probe.reset_mock()
        for minutes in (15, 30, 120, 200):
            await self.sp.tick(self.OUTSIDE + timedelta(minutes=minutes))
        self.probe.assert_not_awaited()

    async def test_ac3_window_edges_one_hour_before_start_to_one_hour_after_end(self):
        cases = [(START - timedelta(hours=1, seconds=1), False), (START - timedelta(hours=1), True),
                 (END + timedelta(hours=1), True), (END + timedelta(hours=1, seconds=1), False)]
        for moment, expected in cases:
            fresh = load_fresh_poller()
            probe = mock.AsyncMock(return_value=COMPLETE)
            with mock.patch.object(fresh, "probe_archive", new=probe, create=True), \
                    mock.patch.object(fresh, "calendar_sessions", lambda now: [calendar_race()]):
                await fresh.tick(moment - timedelta(minutes=20))
                probe.reset_mock()
                await fresh.tick(moment)
            self.assertEqual(probe.await_count == 1, expected, moment)

    async def test_ac3_never_probes_while_signalr_is_connected(self):
        await self.sp.tick(self.INSIDE)
        self.assertEqual(self.probe.await_count, 1, "no server-start check was made")
        self.probe.reset_mock()
        self.set_connected(True)
        for minutes in (15, 30, 45, 60):
            await self.sp.tick(self.INSIDE + timedelta(minutes=minutes))
        self.probe.assert_not_awaited()

    async def test_ac1_scheduled_complete_creates_nothing(self):
        await self.sp.tick(self.INSIDE)
        await self.sp.tick(self.INSIDE + timedelta(minutes=15))
        self.assert_nothing_created()

    async def test_ac7_generating_on_server_start_inside_session_starts_recording_from_session_info(self):
        self.probe.return_value = GENERATING
        await self.sp.tick(START + timedelta(minutes=40))
        self.start_live.assert_awaited_once()
        self.assert_folder_resolved_from_session_info()

    async def test_generating_without_session_info_starts_recording_from_the_calendar(self):
        self.probe.return_value = {"status": "Generating", "session_info": None}
        await self.sp.tick(self.INSIDE)
        self.start_live.assert_awaited_once()
        self.assert_folder_resolved_from_session_info()

    async def test_ac2_generating_on_scheduled_check_starts_recording(self):
        await self.sp.tick(self.INSIDE)
        self.probe.return_value = GENERATING
        await self.sp.tick(self.INSIDE + timedelta(minutes=15))
        self.start_live.assert_awaited_once()
        self.assert_folder_resolved_from_session_info()

    async def test_d2_d8_generating_again_after_the_capture_ended_reuses_the_same_folder(self):
        self.probe.return_value = GENERATING
        await self.sp.tick(START + timedelta(minutes=10))
        self.sp.clear_active()
        await self.sp.tick(START + timedelta(minutes=26))
        self.assertEqual(self.probe.await_count, 2)
        self.assertEqual(self.start_live.await_count, 2)
        keys = {(c.kwargs["cache_key"], c.kwargs["session_name"]) for c in self.start_live.await_args_list}
        self.assertEqual(keys, {("2031_03_melbourne", "Race")})

    def test_d8_ended_sessions_reattach_and_end_plus_one_hour_machinery_is_removed(self):
        for name in ("ended_sessions", "REATTACH_MAX_AGE", "session_file_state"):
            self.assertFalse(hasattr(self.sp, name), name)


class ConnectionStatus(Env):
    def test_d1_live_when_connected_and_session_live(self):
        self.set_connected(True, session_live=True)
        self.assertEqual(self.sp.connection_status(), "LIVE")

    def test_d1_awaiting_when_connected_but_archive_not_generating(self):
        self.set_connected(True, session_live=False)
        self.assertEqual(self.sp.connection_status(), "Connected (awaiting session start)")

    def test_d1_nothing_when_not_connected(self):
        self.set_connected(False)
        self.assertIsNone(self.sp.connection_status())


if __name__ == "__main__":
    unittest.main()
