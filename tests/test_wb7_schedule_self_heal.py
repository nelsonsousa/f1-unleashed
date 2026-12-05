"""Wb7 schedule self heal."""
import asyncio
import time
import unittest
from unittest import mock

import pandas as pd

from app import settings as settings_store
from app import main
from app.services import calendar_service


def _good_schedule():
    return pd.DataFrame([{
        "RoundNumber": 1,
        "EventName": "Bahrain Grand Prix",
        "Location": "Sakhir",
        "Session1": "Practice 1", "Session1DateUtc": "2026-03-06T11:30:00",
        "Session5": "Race", "Session5DateUtc": "2026-03-08T15:00:00",
    }])


def _empty_schedule():
    return pd.DataFrame([])


def _good_store():
    return {
        "events": [{
            "year": 2026, "event_name": "Bahrain Grand Prix", "status": "active",
            "sessions": [
                {"session_type": "Practice 1", "start_utc": "2026-03-06T11:30:00", "location": "Sakhir"},
                {"session_type": "Race", "start_utc": "2026-03-08T15:00:00", "location": "Sakhir"},
            ],
        }],
    }


class _ClearCacheMixin:
    def setUp(self):
        super().setUp()
        calendar_service._schedule_cache.clear()
        self.addCleanup(calendar_service._schedule_cache.clear)


class FetchFailureRetryAndFallback(_ClearCacheMixin, unittest.TestCase):
    """Fetch failure retry and fallback."""

    def test_persistent_failure_retries_up_to_configured_attempts(self):
        call_count = {"n": 0}

        def fake_refresh(year):
            call_count["n"] += 1
            raise RuntimeError("feed unreachable")

        with mock.patch.object(calendar_service, "refresh_store", side_effect=fake_refresh), \
             mock.patch.object(calendar_service, "_load_store", return_value=_good_store()), \
             mock.patch.object(calendar_service.time, "sleep"):
            calendar_service.get_event_schedule(2026, include_testing=True)

        self.assertEqual(call_count["n"], calendar_service._SCHEDULE_FETCH_RETRIES)

    def test_persistent_failure_falls_back_to_on_disk_store(self):
        with mock.patch.object(calendar_service, "refresh_store",
                                side_effect=RuntimeError("feed unreachable")), \
             mock.patch.object(calendar_service, "_load_store", return_value=_good_store()), \
             mock.patch.object(calendar_service.time, "sleep"):
            result = calendar_service.get_event_schedule(2026, include_testing=True)

        self.assertEqual(result.iloc[0]["EventName"], "Bahrain Grand Prix")
        self.assertEqual(result.iloc[0]["Session1DateUtc"], "2026-03-06T11:30:00")

    def test_persistent_failure_falls_back_to_prior_in_memory_copy(self):
        good_schedule = calendar_service._event_to_schedule_row(
            _good_store()["events"][0], 1)
        good_df = pd.DataFrame([good_schedule])
        calendar_service._schedule_cache[(2026, True)] = (
            good_df, time.monotonic() - calendar_service._SCHEDULE_TTL_S - 1
        )

        empty_store = {"events": []}
        with mock.patch.object(calendar_service, "refresh_store",
                                side_effect=RuntimeError("feed unreachable")), \
             mock.patch.object(calendar_service, "_load_store", return_value=empty_store), \
             mock.patch.object(calendar_service.time, "sleep"):
            result = calendar_service.get_event_schedule(2026, include_testing=True)

        self.assertEqual(result.iloc[0]["EventName"], "Bahrain Grand Prix")

    def test_recovers_once_refresh_succeeds_again(self):
        responses = [RuntimeError("down"), RuntimeError("down"), (_good_store(), set())]

        def fake_refresh(year):
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch.object(calendar_service, "refresh_store", side_effect=fake_refresh), \
             mock.patch.object(calendar_service.time, "sleep"):
            result = calendar_service.get_event_schedule(2026, include_testing=True)

        self.assertEqual(result.iloc[0]["Session1DateUtc"], "2026-03-06T11:30:00")
        self.assertIn((2026, True), calendar_service._schedule_cache)

    def test_no_fallback_available_raises(self):
        with mock.patch.object(calendar_service, "refresh_store",
                                side_effect=RuntimeError("feed unreachable")), \
             mock.patch.object(calendar_service, "_load_store", return_value={"events": []}), \
             mock.patch.object(calendar_service.time, "sleep"):
            with self.assertRaises(RuntimeError):
                calendar_service.get_event_schedule(2026, include_testing=True)


class ForceParameter(_ClearCacheMixin, unittest.TestCase):
    """Force parameter."""

    def test_force_refetches_within_ttl(self):
        good_schedule = calendar_service._event_to_schedule_row(
            _good_store()["events"][0], 1)
        calendar_service._schedule_cache[(2026, True)] = (
            pd.DataFrame([good_schedule]), time.monotonic()
        )

        call_count = {"n": 0}

        def fake_refresh(year):
            call_count["n"] += 1
            return _good_store(), set()

        with mock.patch.object(calendar_service, "refresh_store", side_effect=fake_refresh):
            calendar_service.get_event_schedule(2026, include_testing=True, force=True)

        self.assertEqual(call_count["n"], 1)

    def test_without_force_fresh_cache_short_circuits(self):
        good_schedule = calendar_service._event_to_schedule_row(
            _good_store()["events"][0], 1)
        calendar_service._schedule_cache[(2026, True)] = (
            pd.DataFrame([good_schedule]), time.monotonic()
        )

        with mock.patch.object(calendar_service, "refresh_store") as mock_fetch:
            calendar_service.get_event_schedule(2026, include_testing=True)

        mock_fetch.assert_not_called()


class ScheduleSelfHealTask(unittest.IsolatedAsyncioTestCase):
    """Schedule self heal task."""

    def setUp(self):
        main._schedule_self_heal_failures = 0

    async def test_force_refreshes_and_recovers_without_restart(self):
        calls = []

        def fake_get_event_schedule(year, include_testing=False, force=False):
            calls.append(force)
            if len(calls) == 1:
                return _empty_schedule()
            return _good_schedule()

        sleep_calls = []

        async def fake_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 3:
                raise asyncio.CancelledError()

        with mock.patch.object(settings_store, "get", return_value=0), \
             mock.patch.object(main, "get_event_schedule", side_effect=fake_get_event_schedule), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.schedule_self_heal()

        self.assertEqual(calls, [True, True])
        self.assertEqual(main._schedule_self_heal_failures, 0)

    async def test_repeated_failures_are_counted_for_visibility(self):
        def always_empty(year, include_testing=False, force=False):
            return _empty_schedule()

        sleep_calls = []

        async def fake_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 4:
                raise asyncio.CancelledError()

        with mock.patch.object(settings_store, "get", return_value=0), \
             mock.patch.object(main, "get_event_schedule", side_effect=always_empty), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.schedule_self_heal()

        self.assertEqual(main._schedule_self_heal_failures, 3)

    async def test_startup_grace_sleep_uses_settings_value(self):
        sleep_calls = []

        async def fake_sleep(seconds):
            sleep_calls.append(seconds)
            raise asyncio.CancelledError()

        def fake_get(path, default=None):
            if path == "scheduler.serverReadyGraceSeconds":
                return 12
            return default

        with mock.patch.object(settings_store, "get", side_effect=fake_get), \
             mock.patch.object(main, "get_event_schedule"), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            with self.assertRaises(asyncio.CancelledError):
                await main.schedule_self_heal()

        self.assertEqual(sleep_calls, [12])

    async def test_exception_path_sleeps_for_error_recovery_interval(self):
        sleep_calls = []

        async def fake_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 2:
                raise asyncio.CancelledError()

        def fake_get(path, default=None):
            if path == "scheduler.pollErrorRecoverySeconds":
                return 9
            return 0

        with mock.patch.object(settings_store, "get", side_effect=fake_get), \
             mock.patch.object(main, "get_event_schedule", side_effect=RuntimeError("boom")), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            with self.assertRaises(asyncio.CancelledError):
                await main.schedule_self_heal()

        self.assertEqual(sleep_calls, [0, 9])
        self.assertEqual(main._schedule_self_heal_failures, 1)

    async def test_cancellation_inside_the_loop_stops_the_task_cleanly(self):
        sleep_calls = []

        async def fake_sleep(seconds):
            sleep_calls.append(seconds)
            if len(sleep_calls) >= 2:
                raise asyncio.CancelledError()

        with mock.patch.object(settings_store, "get", return_value=0), \
             mock.patch.object(main, "get_event_schedule", return_value=_good_schedule()), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.schedule_self_heal()

        self.assertEqual(len(sleep_calls), 2)

    async def test_cancellation_during_startup_grace_propagates(self):
        async def fake_sleep(seconds):
            raise asyncio.CancelledError()

        with mock.patch.object(settings_store, "get", return_value=0), \
             mock.patch.object(main, "get_event_schedule", return_value=_good_schedule()), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            with self.assertRaises(asyncio.CancelledError):
                await main.schedule_self_heal()


class ScheduleSelfHealLifespanWiring(unittest.IsolatedAsyncioTestCase):
    """Schedule self heal lifespan wiring."""

    async def test_lifespan_starts_and_cancels_schedule_self_heal_task(self):
        created = []
        real_create_task = asyncio.create_task

        def spy_create_task(coro, *a, **kw):
            task = real_create_task(coro, *a, **kw)
            created.append(task)
            return task

        async def immediate_return():
            return

        with mock.patch("app.main.kill_orphan_ffmpeg"), \
             mock.patch.object(main, "live_session_monitor", side_effect=immediate_return), \
             mock.patch.object(main, "session_poll_loop", side_effect=immediate_return), \
             mock.patch.object(main, "schedule_self_heal", side_effect=immediate_return), \
             mock.patch.object(main, "track_map_calendar_poll_task", side_effect=immediate_return), \
             mock.patch.object(main, "track_map_fia_poll_task", side_effect=immediate_return), \
             mock.patch.object(main, "tmp_sweep_task", side_effect=immediate_return), \
             mock.patch.object(main, "_sweep_tmp_dir", return_value=0), \
             mock.patch("asyncio.create_task", side_effect=spy_create_task):
            async with main.lifespan(main.app):
                pass

        self.assertEqual(len(created), 6)
        for t in created:
            self.assertTrue(t.done())


if __name__ == "__main__":
    unittest.main()
