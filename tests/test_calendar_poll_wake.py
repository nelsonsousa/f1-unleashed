import asyncio
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import main
from app.services import calendar_service, document_service, event_key_service

UTC = timezone.utc
DAY = 86400
HOUR = 3600
GUARD = 2.0
NOW = datetime(2026, 10, 8, 20, 0, tzinfo=UTC)
SESSION_START = datetime(2026, 10, 9, 8, 30, tzinfo=UTC)
FAR_START = datetime(2026, 10, 23, 17, 30, tzinfo=UTC)


class _Runaway(BaseException):
    pass


def _event(name, start):
    return {"year": 2026, "event_name": name, "status": "active",
            "sessions": [{"start_utc": start.isoformat(), "end_utc": None}]}


def _fixed_datetime(clock):
    class Fake(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]
    return Fake


def _sched(**overrides):
    base = {"serverReadyGraceSeconds": 0, "trackMapDiscoveryDailyIntervalSeconds": DAY,
            "trackMapDiscoveryHourlyIntervalSeconds": HOUR, "pollErrorRecoverySeconds": 60}
    base.update(overrides)
    return lambda key, default: base.get(key, default)


class StartupWithoutSchedule(unittest.IsolatedAsyncioTestCase):

    async def _drive(self, sleeps, refresh, store_has_events, next_session):
        clock = {"now": NOW}
        log = []
        notices = []
        state = main.TrackMapNoticeState()

        async def fake_sleep(seconds):
            log.append(seconds)
            notices.append(state.current)
            if len(log) > sleeps + 25:
                raise _Runaway("calendar loop did not stop")
            if len(log) > sleeps:
                raise asyncio.CancelledError()
            clock["now"] = clock["now"] + timedelta(seconds=seconds)

        with mock.patch.object(main, "_sched_num", _sched()), \
             mock.patch.object(main, "datetime", _fixed_datetime(clock)), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(main, "get_event_schedule", side_effect=refresh), \
             mock.patch.object(calendar_service, "store_has_events",
                               side_effect=store_has_events, create=True), \
             mock.patch.object(document_service, "_next_session", side_effect=next_session), \
             mock.patch.object(event_key_service, "resolve_event",
                               side_effect=lambda y, n, now=None: {"cache_key": "test-gp"}), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.track_map_calendar_poll_task()
        return log, notices

    async def test_empty_store_is_created_and_next_session_evaluated_without_daily_sleep(self):
        created = {"v": False}
        refreshes = []

        def refresh(year, include_testing=False, force=False):
            refreshes.append((year, include_testing, force))
            created["v"] = True

        def next_session(year, now=None):
            return (_event("Test GP", SESSION_START), SESSION_START) if created["v"] else None

        log, _ = await self._drive(
            2, refresh, lambda year: created["v"], next_session)
        self.assertEqual(refreshes, [(2026, True, True)])
        self.assertEqual(log[:2], [0, HOUR])
        self.assertNotIn(DAY, log)

    async def test_notice_is_published_once_the_store_has_been_created(self):
        created = {"v": False}

        def refresh(year, include_testing=False, force=False):
            created["v"] = True

        def next_session(year, now=None):
            return (_event("Test GP", SESSION_START), SESSION_START) if created["v"] else None

        _, notices = await self._drive(2, refresh, lambda y: created["v"], next_session)
        self.assertIsNone(notices[0])
        self.assertEqual(notices[1].cache_key, "test-gp")

    async def test_refresh_failure_retries_at_the_recovery_interval_not_the_daily_cap(self):
        created = {"v": False}
        attempts = []

        def refresh(year, include_testing=False, force=False):
            attempts.append(1)
            if len(attempts) < 3:
                raise RuntimeError("ICS feed unreachable")
            created["v"] = True

        def next_session(year, now=None):
            return (_event("Test GP", SESSION_START), SESSION_START) if created["v"] else None

        log, _ = await self._drive(4, refresh, lambda y: created["v"], next_session)
        self.assertEqual(log[:4], [0, 60, 60, HOUR])
        self.assertEqual(len(attempts), 3)
        self.assertNotIn(DAY, log)

    async def test_store_with_events_but_no_future_session_does_not_refresh(self):
        refreshes = []
        log, _ = await self._drive(
            2, lambda *a, **k: refreshes.append(1), lambda y: True, lambda y, now=None: None)
        self.assertEqual(refreshes, [])
        self.assertEqual(log[:3], [0, DAY, DAY])


class CalendarChangeWakesPoll(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session = {"v": (_event("Far GP", FAR_START), FAR_START)}
        self.calls = []
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        clock = {"now": NOW}
        self.state = main.TrackMapNoticeState()

        def next_session(year, now=None):
            self.calls.append(1)
            return self.session["v"]

        for p in (
            mock.patch.object(calendar_service, "CACHE_DIR", Path(self.tmp.name)),
            mock.patch.object(main, "_sched_num", _sched(
                trackMapDiscoveryDailyIntervalSeconds=3600, pollErrorRecoverySeconds=0.05)),
            mock.patch.object(main, "datetime", _fixed_datetime(clock)),
            mock.patch.object(main, "_track_map_notice", self.state),
            mock.patch.object(calendar_service, "store_has_events", return_value=True, create=True),
            mock.patch.object(document_service, "_next_session", side_effect=next_session),
            mock.patch.object(event_key_service, "resolve_event",
                              side_effect=lambda y, n, now=None: {"cache_key": "test-gp"}),
        ):
            self.stack.enter_context(p)

    def _ics(self, starts):
        body = ""
        for i, s in enumerate(starts):
            body += (
                f"BEGIN:VEVENT\nUID:u{i}@test\nDTSTAMP:20260101T000000Z\n"
                f"DTSTART:{s.strftime('%Y%m%dT%H%M%SZ')}\n"
                "SUMMARY:F1: Race (Test Grand Prix)\nLOCATION:Monza\nEND:VEVENT\n")
        return "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//test//EN\n" + body + "END:VCALENDAR\n"

    async def _start(self):
        task = asyncio.create_task(main.track_map_calendar_poll_task())
        self.addCleanup(task.cancel)
        for _ in range(200):
            if self.calls:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        self.assertEqual(len(self.calls), 1)
        self.assertIsNone(self.state.current)
        return task

    async def _until_notice(self, timeout):
        end = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < end:
            if self.state.current is not None:
                return True
            await asyncio.sleep(0.01)
        return False

    async def _refresh(self, ics):
        with mock.patch.object(calendar_service, "_fetch", return_value=ics):
            return await asyncio.to_thread(
                main.get_event_schedule, 2026, include_testing=True, force=True)

    async def test_creation_of_the_store_wakes_a_sleeping_poll_task(self):
        await self._start()
        self.session["v"] = (_event("Test GP", SESSION_START), SESSION_START)
        await self._refresh(self._ics([SESSION_START]))
        self.assertTrue(await self._until_notice(GUARD))
        self.assertEqual(self.state.current.cache_key, "test-gp")

    async def test_a_changed_set_from_the_self_heal_refresh_wakes_the_task(self):
        await self._refresh(self._ics([FAR_START]))
        await self._start()
        self.session["v"] = (_event("Test GP", SESSION_START), SESSION_START)
        await self._refresh(self._ics([SESSION_START]))
        self.assertTrue(await self._until_notice(GUARD))

    async def test_a_refresh_that_changes_nothing_does_not_wake_the_task(self):
        await self._refresh(self._ics([FAR_START]))
        await self._start()
        self.session["v"] = (_event("Test GP", SESSION_START), SESSION_START)
        await self._refresh(self._ics([FAR_START]))
        self.assertFalse(await self._until_notice(0.4))
        self.assertEqual(len(self.calls), 1)

    async def test_change_notification_from_a_worker_thread_is_loop_safe(self):
        await self._start()
        self.session["v"] = (_event("Test GP", SESSION_START), SESSION_START)
        await asyncio.to_thread(calendar_service._notify_changed)
        self.assertTrue(await self._until_notice(GUARD))
