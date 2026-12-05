import asyncio
import logging
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import main
from app.services import document_service, event_key_service

UTC = timezone.utc
GUARD = 5
NOTICE_A = main.TrackMapNotice(2026, "A GP", "a", datetime(2026, 10, 9, 8, 30, tzinfo=UTC))
NOTICE_B = main.TrackMapNotice(2026, "B GP", "b", datetime(2026, 10, 23, 17, 30, tzinfo=UTC))


def _sched(hourly=3600):
    table = {"serverReadyGraceSeconds": 0, "trackMapDiscoveryHourlyIntervalSeconds": hourly,
             "trackMapDiscoveryDailyIntervalSeconds": hourly, "pollErrorRecoverySeconds": 0.1}
    return lambda key, default: table.get(key, default)


def _next_session(active):
    def next_session(year, now=None):
        start = datetime.now(UTC) + timedelta(hours=23 if active else 100)
        return ({"year": 2026, "event_name": "Real GP", "status": "active", "sessions": []}, start)
    return next_session


async def _within(coro, seconds):
    task = asyncio.ensure_future(coro)
    done, pending = await asyncio.wait({task}, timeout=seconds)
    if pending:
        task.cancel()
        await asyncio.wait({task}, timeout=seconds)
        raise asyncio.TimeoutError()
    return task.result()


class _World:
    def __init__(self, active, hourly=3600):
        self.active = active
        self.hourly = hourly
        self.state = main.TrackMapNoticeState()
        self.attempts = []
        self._tmp = tempfile.TemporaryDirectory()
        self._patches = [
            mock.patch.object(main, "_sched_num", _sched(hourly)),
            mock.patch.object(main, "_track_map_notice", self.state),
            mock.patch.object(main, "CACHE_DIR", Path(self._tmp.name)),
            mock.patch.object(main, "get_or_start_track_map_build",
                              lambda y, n, k: self.attempts.append((y, n, k))),
            mock.patch.object(document_service, "_next_session", _next_session(active)),
            mock.patch.object(event_key_service, "resolve_event",
                              lambda y, n, at=None: {"cache_key": "real-gp"}),
        ]

    def __enter__(self):
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    async def ready(self, timeout=3):
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while loop.time() < end:
            if self.active and self.state.current is not None and self.attempts:
                return True
            if not self.active and not self.attempts and self.state.current is None:
                await asyncio.sleep(0.15)
                return True
            await asyncio.sleep(0.01)
        return False


class WaitChangeCancellation(unittest.IsolatedAsyncioTestCase):

    async def _cancel_when_signalled(self, timeout):
        state = main.TrackMapNoticeState()
        state.snapshot()
        task = asyncio.create_task(state.wait_change(timeout))
        await asyncio.sleep(0)
        state.publish(NOTICE_A)
        task.cancel()
        done, pending = await asyncio.wait({task}, timeout=GUARD)
        self.assertFalse(pending)
        return task

    async def test_cancel_in_the_iteration_the_change_is_published_still_cancels_with_a_timeout(self):
        task = await self._cancel_when_signalled(3600)
        self.assertTrue(task.cancelled())

    async def test_cancel_in_the_iteration_the_change_is_published_still_cancels_without_a_timeout(self):
        task = await self._cancel_when_signalled(None)
        self.assertTrue(task.cancelled())

    async def test_returns_after_the_timeout_without_a_change(self):
        state = main.TrackMapNoticeState()
        state.snapshot()
        loop = asyncio.get_running_loop()
        started = loop.time()
        await asyncio.wait_for(state.wait_change(0.05), GUARD)
        self.assertGreaterEqual(loop.time() - started, 0.04)

    async def test_the_timeout_is_passed_through_unchanged(self):
        state = main.TrackMapNoticeState()
        state.snapshot()
        with mock.patch.object(asyncio, "timeout", wraps=asyncio.timeout) as timeout:
            await asyncio.wait_for(state.wait_change(0.05), GUARD)
            timeout.assert_called_once_with(0.05)
            timeout.reset_mock()
            state.publish(NOTICE_A)
            await asyncio.wait_for(state.wait_change(None), GUARD)
            timeout.assert_called_once_with(None)

    async def test_returns_on_a_change_long_before_the_timeout(self):
        state = main.TrackMapNoticeState()
        state.snapshot()
        task = asyncio.create_task(state.wait_change(3600))
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        state.publish(NOTICE_A)
        await asyncio.wait_for(task, GUARD)


class ShutdownOrders(unittest.IsolatedAsyncioTestCase):

    async def _run(self, active, order):
        with _World(active) as world:
            cal = asyncio.create_task(main.track_map_calendar_poll_task())
            fia = asyncio.create_task(main.track_map_fia_poll_task())
            self.addCleanup(lambda: [t.cancel() for t in (cal, fia)])
            self.assertTrue(await world.ready())
            if order == "calendar_first":
                cal.cancel()
                await asyncio.wait({cal}, timeout=GUARD)
                fia.cancel()
            elif order == "fia_first":
                fia.cancel()
                await asyncio.wait({fia}, timeout=GUARD)
                cal.cancel()
            else:
                cal.cancel()
                fia.cancel()
            done, pending = await asyncio.wait({cal, fia}, timeout=GUARD)
            self.assertEqual(pending, set(), "a poll task did not end after cancel()")
            self.assertTrue(cal.done() and fia.done())
            self.assertIsNone(world.state.current)

    async def test_calendar_first_with_an_active_notice(self):
        await self._run(True, "calendar_first")

    async def test_fia_first_with_an_active_notice(self):
        await self._run(True, "fia_first")

    async def test_simultaneous_with_an_active_notice(self):
        await self._run(True, "simultaneous")

    async def test_calendar_first_with_an_idle_notice(self):
        await self._run(False, "calendar_first")

    async def test_fia_first_with_an_idle_notice(self):
        await self._run(False, "fia_first")

    async def test_simultaneous_with_an_idle_notice(self):
        await self._run(False, "simultaneous")


def _lifespan_patches():
    async def forever():
        await asyncio.sleep(3600)

    live = mock.MagicMock()
    live.stop = mock.AsyncMock()
    return live, (
        mock.patch("app.main.kill_orphan_ffmpeg"),
        mock.patch.object(main, "_sweep_tmp_dir", return_value=0),
        mock.patch.object(main, "live_session_monitor", side_effect=forever),
        mock.patch.object(main, "session_poll_loop", side_effect=forever),
        mock.patch.object(main, "schedule_self_heal", side_effect=forever),
        mock.patch.object(main, "tmp_sweep_task", side_effect=forever),
        mock.patch.object(main, "live_capture", live),
        mock.patch.dict(main._active_live_capture, {"session_id": "cap-1"}),
    )


class LifespanShutdown(unittest.IsolatedAsyncioTestCase):

    async def _lifespan_once(self, world):
        live, patches = _lifespan_patches()
        for p in patches:
            p.start()
        try:
            async with main.lifespan(main.app):
                self.assertTrue(await world.ready())
                self.assertEqual(world.state.current is not None, world.active)
            return live
        finally:
            for p in reversed(patches):
                p.stop()

    async def _assert_clean_shutdown(self, active):
        with _World(active) as world:
            try:
                live = await _within(self._lifespan_once(world), GUARD)
            except asyncio.TimeoutError:
                self.fail("lifespan shutdown did not finish within %d s" % GUARD)
            live.stop.assert_awaited_once_with("cap-1")
            self.assertIsNone(world.state.current)
            return world

    async def test_shutdown_completes_with_an_active_notice(self):
        world = await self._assert_clean_shutdown(True)
        self.assertGreaterEqual(len(world.attempts), 1)

    async def test_shutdown_completes_with_an_idle_notice(self):
        world = await self._assert_clean_shutdown(False)
        self.assertEqual(world.attempts, [])

    async def test_no_poll_task_survives_the_lifespan(self):
        before = set(asyncio.all_tasks())
        await self._assert_clean_shutdown(True)
        await asyncio.sleep(0)
        leftover = [t for t in asyncio.all_tasks() - before
                    if t is not asyncio.current_task() and not t.done()]
        self.assertEqual(leftover, [])


class LifespanCancelsBothBeforeAwaiting(unittest.IsolatedAsyncioTestCase):

    async def _shutdown(self, calendar, fia):
        _, patches = _lifespan_patches()
        patches = patches + (
            mock.patch.object(main, "track_map_calendar_poll_task", side_effect=calendar),
            mock.patch.object(main, "track_map_fia_poll_task", side_effect=fia))
        for p in patches:
            p.start()
        try:
            async with main.lifespan(main.app):
                await asyncio.sleep(0.01)
        finally:
            for p in reversed(patches):
                p.stop()

    async def test_a_slow_cancel_handler_does_not_delay_the_other_tasks_cancellation(self):
        events = []

        async def calendar():
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                events.append("calendar cancel handler start")
                await asyncio.sleep(0.1)
                events.append("calendar ended")

        async def fia():
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                events.append("fia cancelled")
                raise

        await _within(self._shutdown(calendar, fia), GUARD)
        self.assertIn("fia cancelled", events)
        self.assertLess(events.index("fia cancelled"), events.index("calendar ended"))

    async def test_lifespan_waits_for_both_tasks_to_end(self):
        ended = []

        def make(name):
            async def task():
                try:
                    await asyncio.sleep(3600)
                except asyncio.CancelledError:
                    await asyncio.sleep(0.05)
                    ended.append(name)
                    raise
            return task

        await _within(self._shutdown(make("calendar"), make("fia")), GUARD)
        self.assertEqual(sorted(ended), ["calendar", "fia"])


class ThreeConsecutiveLifespans(unittest.TestCase):

    def test_three_lifespans_in_one_process_end_clean_with_an_active_notice(self):
        results = []
        with _World(True, hourly=0.2) as world:
            live, patches = _lifespan_patches()
            for p in patches:
                p.start()
            self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

            async def one():
                before = len(world.attempts)
                async with main.lifespan(main.app):
                    loop = asyncio.get_running_loop()
                    end = loop.time() + 3
                    while len(world.attempts) - before < 2 and loop.time() < end:
                        await asyncio.sleep(0.02)
                    mid = world.state.current is not None
                return len(world.attempts) - before, mid

            for _ in range(3):
                try:
                    attempts, mid = asyncio.run(_within(one(), GUARD))
                except asyncio.TimeoutError:
                    self.fail("a lifespan did not finish: shutdown hang")
                results.append((attempts, mid, world.state.current is None))
        self.assertEqual([r[1] for r in results], [True] * 3)
        self.assertEqual([r[2] for r in results], [True] * 3)
        for attempts, _, _ in results:
            self.assertGreaterEqual(attempts, 2)
            self.assertLessEqual(attempts, 6)
        self.assertEqual(live.stop.await_count, 3)

    def test_no_error_is_logged_across_lifespans(self):
        with _World(True, hourly=0.2) as world:
            live, patches = _lifespan_patches()
            for p in patches:
                p.start()
            self.addCleanup(lambda: [p.stop() for p in reversed(patches)])

            async def one():
                async with main.lifespan(main.app):
                    await world.ready()

            with self.assertNoLogs(main.logger, level=logging.ERROR):
                for _ in range(2):
                    try:
                        asyncio.run(_within(one(), GUARD))
                    except asyncio.TimeoutError:
                        self.fail("a lifespan did not finish: shutdown hang")


class PublishInsideTheAttemptWindow(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.state = main.TrackMapNoticeState()
        self.attempts = []
        self.hook = None
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)

        def build(year, name, key):
            self.attempts.append(key)
            if self.hook:
                self.hook(key)

        for p in (mock.patch.object(main, "_sched_num", _sched()),
                  mock.patch.object(main, "_track_map_notice", self.state),
                  mock.patch.object(main, "get_or_start_track_map_build", build),
                  mock.patch.object(main, "CACHE_DIR", Path(tmp.name))):
            p.start()
            self.addCleanup(p.stop)

    async def _start(self):
        task = asyncio.create_task(main.track_map_fia_poll_task())
        self.addCleanup(task.cancel)
        for _ in range(40):
            await asyncio.sleep(0)
        return task

    async def test_a_notice_change_published_inside_the_attempt_is_not_lost(self):
        self.state.publish(NOTICE_A)
        self.hook = lambda key: self.state.publish(NOTICE_B) if key == "a" else None
        await self._start()
        self.assertEqual(self.attempts, ["a", "b"])

    async def test_a_clear_inside_the_attempt_is_not_lost(self):
        self.state.publish(NOTICE_A)
        self.hook = lambda key: self.state.clear() if key == "a" else None
        await self._start()
        self.assertEqual(self.attempts, ["a"])
        self.state.publish(NOTICE_B)
        for _ in range(40):
            await asyncio.sleep(0)
        self.assertEqual(self.attempts, ["a", "b"])

    async def test_two_changes_inside_the_attempt_end_on_the_last_one(self):
        self.state.publish(NOTICE_A)
        other = main.TrackMapNotice(2026, "C GP", "c", NOTICE_A.session_start)

        def hook(key):
            if key == "a":
                self.state.publish(NOTICE_B)
                self.state.publish(other)
        self.hook = hook
        await self._start()
        self.assertEqual(self.attempts[-1], "c")

    async def test_an_unchanged_identity_inside_the_attempt_does_not_trigger_a_second_attempt(self):
        self.state.publish(NOTICE_A)
        self.hook = lambda key: self.state.publish(NOTICE_A._replace(
            session_start=NOTICE_A.session_start + timedelta(hours=4)))
        await self._start()
        self.assertEqual(self.attempts, ["a"])


if __name__ == "__main__":
    unittest.main()
