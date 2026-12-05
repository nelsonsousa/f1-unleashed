import asyncio
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import settings as settings_store
from app import main
from app.services import document_service, event_key_service

UTC = timezone.utc
DAY = 86400
HOUR = 3600
MARGIN = getattr(main, "CALENDAR_POLL_MARGIN_SECONDS", 1)


class _Runaway(BaseException):
    pass


def _guard_state(state, stop, limit=500):
    real_snapshot = state.snapshot
    real_wait = state.wait_change
    calls = []

    def check():
        calls.append(1)
        if stop["on"] or len(calls) > limit:
            raise _Runaway("fia loop did not stop")

    def snapshot():
        check()
        return real_snapshot()

    async def wait_change(timeout=None):
        check()
        await real_wait(timeout)

    state.snapshot = snapshot
    state.wait_change = wait_change


def dt(*a, **k):
    return datetime(*a, tzinfo=UTC, **k)


class _Clock:
    def __init__(self, start):
        self.now = start


def _fake_datetime_class(clock):
    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now
    return FakeDatetime


def _settings(**overrides):
    base = {
        "serverReadyGraceSeconds": 0,
        "trackMapDiscoveryDailyIntervalSeconds": DAY,
        "trackMapDiscoveryHourlyIntervalSeconds": HOUR,
        "pollErrorRecoverySeconds": 60,
    }
    base.update(overrides)

    def fake_get(path, default=None):
        if path.startswith("scheduler."):
            return base.get(path.split(".", 1)[1], default)
        return default
    return fake_get


def _fractional_settings(**overrides):
    base = {"serverReadyGraceSeconds": 0, "trackMapDiscoveryDailyIntervalSeconds": DAY,
            "trackMapDiscoveryHourlyIntervalSeconds": HOUR, "pollErrorRecoverySeconds": 60}
    base.update(overrides)
    return lambda key, default: base.get(key, default)


def _event(name, starts, year=2026):
    return {"year": year, "event_name": name, "status": "active",
            "sessions": [{"start_utc": s.isoformat(), "end_utc": None} for s in starts]}


WEEKEND = _event("Test GP", [dt(2026, 10, 9, 8, 30), dt(2026, 10, 9, 12, 30),
                             dt(2026, 10, 10, 8, 30), dt(2026, 10, 10, 14, 0),
                             dt(2026, 10, 11, 13, 0)])
NEXT_EVENT = _event("Next GP", [dt(2026, 10, 23, 17, 30)])


def _next_session_from(events, clock):
    def next_session(year, now=None):
        best = None
        for e in events:
            for s in e["sessions"]:
                st = datetime.fromisoformat(s["start_utc"])
                if st > clock.now and (best is None or st < best[1]):
                    best = (e, st)
        return best
    return next_session


class CalendarPollLoop(unittest.IsolatedAsyncioTestCase):

    async def _drive(self, events, start, sleeps, resolve="default", settings_overrides=None,
                     next_session_side_effect=None):
        clock = _Clock(start)
        log = []
        state = main.TrackMapNoticeState()

        async def fake_sleep(seconds):
            log.append((clock.now, seconds, state.current))
            if len(log) > sleeps + 25:
                raise _Runaway("calendar loop did not stop")
            if len(log) > sleeps:
                raise asyncio.CancelledError()
            clock.now = clock.now + timedelta(seconds=seconds)

        if resolve == "default":
            resolve = lambda year, name, now=None: {"cache_key": name.lower().replace(" ", "-")}
        ns = next_session_side_effect or _next_session_from(events, clock)
        with mock.patch.object(settings_store, "get",
                               side_effect=_settings(**(settings_overrides or {}))), \
             mock.patch.object(main, "datetime", _fake_datetime_class(clock)), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(document_service, "_next_session", side_effect=ns), \
             mock.patch.object(main.calendar_service, "store_has_events", return_value=True), \
             mock.patch.object(event_key_service, "resolve_event", side_effect=resolve), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.track_map_calendar_poll_task()
        return log, state

    async def test_nelson_scenario_rule_anchored(self):
        start = dt(2026, 10, 6, 11, 0)
        log, state = await self._drive([WEEKEND, NEXT_EVENT], start, sleeps=400)
        wakes = [(t, s, n is not None) for t, s, n in log]
        by_time = {t: (s, w) for t, s, w in wakes}

        self.assertEqual(wakes[0], (start, 0, False))
        self.assertEqual(wakes[1][0], start)
        self.assertEqual(wakes[1][1], 21 * HOUR + 30 * 60 + MARGIN)

        daily_wakes = [t for t, s, w in wakes[1:] if not w and t < dt(2026, 10, 9)]
        self.assertEqual(daily_wakes, [dt(2026, 10, 6, 11, 0),
                                       dt(2026, 10, 7, 8, 30, MARGIN)])

        thursday = dt(2026, 10, 8, 8, 30, MARGIN)
        self.assertIn(thursday, by_time)
        self.assertEqual(by_time[thursday], (HOUR, True))
        self.assertEqual(
            [t for t, s, w in wakes if dt(2026, 10, 8, 8, 30) <= t <= dt(2026, 10, 8, 10, 40)],
            [dt(2026, 10, 8, 8, 30, MARGIN), dt(2026, 10, 8, 9, 30, MARGIN),
             dt(2026, 10, 8, 10, 30, MARGIN)])

        hourly_weekend = [t for t, s, w in wakes
                          if dt(2026, 10, 8, 8, 30) <= t <= dt(2026, 10, 11, 13, 0)]
        self.assertTrue(all(w for t, s, w in wakes if t in hourly_weekend))
        self.assertTrue(all(s == HOUR for t, s, w in wakes if t in hourly_weekend))
        gaps = [(b - a).total_seconds() for a, b in zip(hourly_weekend, hourly_weekend[1:])]
        self.assertTrue(all(g == HOUR for g in gaps))

        after_race = [(t, s, w) for t, s, w in wakes if t > dt(2026, 10, 11, 13, 0)]
        self.assertEqual(after_race[0], (dt(2026, 10, 11, 13, 30, MARGIN), 4 * HOUR, False))
        self.assertEqual(
            [t for t, s, w in after_race[:3]],
            [dt(2026, 10, 11, 13, 30, MARGIN), dt(2026, 10, 11, 17, 30, MARGIN),
             dt(2026, 10, 12, 17, 30, MARGIN)])
        self.assertIn(dt(2026, 10, 22, 17, 30, MARGIN), by_time)
        self.assertEqual(by_time[dt(2026, 10, 22, 17, 30, MARGIN)], (HOUR, True))

    async def test_startup_inside_window_publishes_right_after_grace(self):
        start = dt(2026, 10, 8, 20, 0)
        log, state = await self._drive([WEEKEND], start, sleeps=1,
                                       settings_overrides={"serverReadyGraceSeconds": 5})
        self.assertEqual(log[0][:2], (start, 5))
        self.assertEqual(log[1][1], HOUR)
        self.assertEqual(log[1][2].cache_key, "test-gp")
        self.assertEqual(log[1][2].session_start, dt(2026, 10, 9, 8, 30))
        self.assertEqual((log[1][2].year, log[1][2].event_name), (2026, "Test GP"))

    async def test_no_future_session_sleeps_cap_without_notice(self):
        log, state = await self._drive([], dt(2026, 10, 6, 11, 0), sleeps=2,
                                       settings_overrides={"trackMapDiscoveryDailyIntervalSeconds": 7200})
        self.assertEqual([s for _, s, _ in log[:3]], [0, 7200, 7200])
        self.assertTrue(all(n is None for _, _, n in log))

    async def test_unresolvable_event_within_window_publishes_nothing(self):
        log, state = await self._drive([WEEKEND], dt(2026, 10, 8, 20, 0), sleeps=1,
                                       resolve=lambda y, n, now=None: None)
        self.assertIsNone(log[1][2])
        self.assertEqual(log[1][1], HOUR)

    async def test_exception_clears_notice_sleeps_recovery_and_recovers(self):
        calls = {"n": 0}

        def flaky(year, now=None):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("calendar unreadable")
            return (WEEKEND, dt(2026, 10, 9, 8, 30))

        log, state = await self._drive([WEEKEND], dt(2026, 10, 8, 20, 0), sleeps=3,
                                       next_session_side_effect=flaky)
        self.assertEqual([s for _, s, _ in log[:4]], [0, HOUR, 60, HOUR])
        self.assertIsNotNone(log[1][2])
        self.assertIsNone(log[2][2])
        self.assertIsNotNone(log[3][2])
        self.assertEqual(main._track_map_calendar_poll_failures, 0)

    async def test_cancellation_clears_notice(self):
        log, state = await self._drive([WEEKEND], dt(2026, 10, 8, 20, 0), sleeps=1)
        self.assertIsNone(state.current)

    async def test_session_moved_earlier_is_noticed_at_next_wake(self):
        clock_start = dt(2026, 10, 6, 11, 0)
        moved = _event("Test GP", [dt(2026, 10, 7, 8, 30)])
        calls = {"n": 0}

        def moving(year, now=None):
            calls["n"] += 1
            if calls["n"] == 1:
                return (WEEKEND, dt(2026, 10, 9, 8, 30))
            return (moved, dt(2026, 10, 7, 8, 30))

        log, state = await self._drive([WEEKEND], clock_start, sleeps=2,
                                       next_session_side_effect=moving)
        self.assertIsNone(log[1][2])
        self.assertLessEqual(log[1][1], DAY)
        self.assertIsNotNone(log[2][2])

    async def test_year_arguments_follow_the_event_not_the_clock(self):
        now = dt(2026, 12, 31, 12, 0)
        event = _event("Z GP", [dt(2027, 1, 1, 8, 0)], year=2027)
        next_session_calls, resolve_calls = [], []

        def next_session(year, at=None):
            next_session_calls.append((year, at))
            return (event, dt(2027, 1, 1, 8, 0))

        def resolve(year, name, at=None):
            resolve_calls.append((year, name))
            return {"cache_key": "2027-01-01_z"}

        log, state = await self._drive([], now, sleeps=1, resolve=resolve,
                                       next_session_side_effect=next_session)
        self.assertEqual(next_session_calls, [(2026, now)])
        self.assertEqual(resolve_calls, [(2027, "Z GP")])
        published = log[1][2]
        self.assertEqual(published, main.TrackMapNotice(2027, "Z GP", "2027-01-01_z",
                                                        dt(2027, 1, 1, 8, 0)))

    async def test_first_check_is_at_t_minus_24h_whatever_the_seconds(self):
        for seconds in (0, 1, 2, 30, 59):
            for micro in (0, 400000):
                with self.subTest(seconds=seconds, micro=micro):
                    start = dt(2026, 10, 9, 8, 30, seconds, micro)
                    event = _event("Test GP", [start])
                    log, state = await self._drive([event], dt(2026, 10, 6, 11, 0), sleeps=6)
                    first_notice = [t for t, s, n in log if n is not None][0]
                    offset = first_notice - (start - timedelta(hours=24))
                    self.assertGreaterEqual(offset, timedelta(0))
                    self.assertLessEqual(offset, timedelta(seconds=1))

    async def test_defaults_apply_when_the_settings_are_unset(self):
        clock = _Clock(dt(2026, 10, 6, 10, 59, 55, 500000))
        sleeps = []
        state = main.TrackMapNoticeState()

        async def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) > 30:
                raise _Runaway("calendar loop did not stop")
            if len(sleeps) >= 3:
                raise asyncio.CancelledError()
            clock.now = clock.now + timedelta(seconds=seconds)

        far = _event("Far GP", [dt(2026, 10, 12, 11, 0)])
        with mock.patch.object(settings_store, "get", side_effect=lambda path, default=None: default), \
             mock.patch.object(main, "datetime", _fake_datetime_class(clock)), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(document_service, "_next_session",
                               side_effect=_next_session_from([far], clock)), \
             mock.patch.object(main.calendar_service, "store_has_events", return_value=True), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.track_map_calendar_poll_task()
        self.assertEqual(sleeps[:2], [5, DAY])

    async def test_hourly_default_applies_when_the_setting_is_unset(self):
        clock = _Clock(dt(2026, 10, 8, 20, 0))
        sleeps = []
        state = main.TrackMapNoticeState()

        async def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) > 30:
                raise _Runaway("calendar loop did not stop")
            if len(sleeps) >= 2:
                raise asyncio.CancelledError()

        with mock.patch.object(settings_store, "get", side_effect=lambda path, default=None: default), \
             mock.patch.object(main, "datetime", _fake_datetime_class(clock)), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(document_service, "_next_session",
                               side_effect=_next_session_from([WEEKEND], clock)), \
             mock.patch.object(event_key_service, "resolve_event",
                               side_effect=lambda y, n, now=None: {"cache_key": "k"}), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.track_map_calendar_poll_task()
        self.assertEqual(sleeps, [5, HOUR])


class FiaPollLoop(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.NOTICE_A = main.TrackMapNotice(2026, "Test GP", "test-gp", dt(2026, 10, 9, 8, 30))
        self.NOTICE_B = main.TrackMapNotice(2026, "Next GP", "next-gp", dt(2026, 10, 23, 17, 30))

    def _make_files(self, cache_dir, notice):
        event_dir = cache_dir / str(notice.year) / notice.cache_key
        event_dir.mkdir(parents=True, exist_ok=True)
        (event_dir / "trackMap.svg").write_text("<svg/>")
        (event_dir / "trackMetadata.json").write_text("{}")

    async def _drive(self, initial, script, files_for=None, discover_side_effect=None,
                     settings_overrides=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache_dir = Path(tmp.name)
        if files_for is not None:
            self._make_files(cache_dir, files_for)
        clock = _Clock(dt(2026, 10, 8, 8, 30))
        state = main.TrackMapNoticeState()
        state.publish(initial)
        attempts = []
        waits = []
        sleeps = []
        self.build_args = []

        def discover(year, name, cache_key):
            attempts.append((clock.now, name))
            self.build_args.append((year, name, cache_key))
            if discover_side_effect is not None and len(attempts) == 1:
                raise discover_side_effect

        async def fake_wait(timeout=None):
            waits.append((clock.now, timeout))
            if len(waits) > 60:
                raise _Runaway("fia loop did not stop")
            if not script:
                raise asyncio.CancelledError()
            step = script.pop(0)
            step(clock, state, cache_dir, timeout)

        async def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) > 60:
                raise _Runaway("fia loop did not stop")

        state.wait_change = fake_wait
        with mock.patch.object(settings_store, "get",
                               side_effect=_settings(**(settings_overrides or {}))), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(main, "get_or_start_track_map_build", side_effect=discover), \
             mock.patch.object(main, "CACHE_DIR", cache_dir), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep):
            await main.track_map_fia_poll_task()
        return attempts, waits, sleeps

    @staticmethod
    def tick(clock, state, cache_dir, timeout):
        clock.now = clock.now + timedelta(seconds=timeout)

    async def test_idle_without_notice(self):
        attempts, waits, _ = await self._drive(None, [])
        self.assertEqual(attempts, [])
        self.assertEqual(waits, [(dt(2026, 10, 8, 8, 30), None)])

    async def test_attempts_at_once_then_hourly(self):
        attempts, waits, _ = await self._drive(
            self.NOTICE_A, [self.tick, self.tick, self.tick])
        self.assertEqual([t for t, _ in attempts],
                         [dt(2026, 10, 8, 8, 30), dt(2026, 10, 8, 9, 30),
                          dt(2026, 10, 8, 10, 30), dt(2026, 10, 8, 11, 30)])
        self.assertTrue(all(w == HOUR for _, w in waits))
        self.assertEqual(attempts[0][1], "Test GP")

    async def test_files_appear_stops_polling_although_notice_remains(self):
        def make(clock, state, cache_dir, timeout):
            self._make_files(cache_dir, self.NOTICE_A)
            self.tick(clock, state, cache_dir, timeout)
        attempts, waits, _ = await self._drive(self.NOTICE_A, [make, self.tick, self.tick])
        self.assertEqual(len(attempts), 1)
        self.assertEqual([w for _, w in waits], [HOUR, None, None, None])

    async def test_files_already_exist_no_attempt(self):
        attempts, waits, _ = await self._drive(self.NOTICE_A, [], files_for=self.NOTICE_A)
        self.assertEqual(attempts, [])
        self.assertEqual(waits[0][1], None)

    async def test_notice_cleared_goes_idle(self):
        def clear(clock, state, cache_dir, timeout):
            state.clear()
        attempts, waits, _ = await self._drive(self.NOTICE_A, [clear])
        self.assertEqual(len(attempts), 1)
        self.assertEqual([w for _, w in waits], [HOUR, None])

    async def test_event_change_attempts_the_new_event_at_once(self):
        def change(clock, state, cache_dir, timeout):
            clock.now = clock.now + timedelta(seconds=600)
            state.publish(self.NOTICE_B)
        attempts, waits, _ = await self._drive(self.NOTICE_A, [change])
        self.assertEqual([(t, n) for t, n in attempts],
                         [(dt(2026, 10, 8, 8, 30), "Test GP"),
                          (dt(2026, 10, 8, 8, 40), "Next GP")])

    async def test_event_change_to_one_with_files_stops(self):
        def change(clock, state, cache_dir, timeout):
            self._make_files(cache_dir, self.NOTICE_B)
            state.publish(self.NOTICE_B)
        attempts, waits, _ = await self._drive(self.NOTICE_A, [change])
        self.assertEqual(len(attempts), 1)
        self.assertEqual(waits[-1][1], None)

    async def test_exception_in_attempt_sleeps_recovery_and_loop_continues(self):
        attempts, waits, sleeps = await self._drive(
            self.NOTICE_A, [self.tick], discover_side_effect=RuntimeError("fia down"),
            settings_overrides={"pollErrorRecoverySeconds": 7})
        self.assertEqual(sleeps, [0, 7])
        self.assertEqual(len(attempts), 3)
        self.assertEqual(main._track_map_fia_poll_failures, 0)

    async def test_startup_grace_from_settings(self):
        _, _, sleeps = await self._drive(None, [], settings_overrides={"serverReadyGraceSeconds": 42})
        self.assertEqual(sleeps, [42])

    async def test_build_receives_year_name_and_cache_key_of_the_notice(self):
        notice = main.TrackMapNotice(2027, "Z GP", "2027-03-01_z", dt(2027, 3, 1, 8, 0))
        await self._drive(notice, [])
        self.assertEqual(self.build_args, [(2027, "Z GP", "2027-03-01_z")])

    async def test_files_are_looked_up_under_the_notified_year_and_cache_key(self):
        notice = main.TrackMapNotice(2027, "Z GP", "2027-03-01_z", dt(2027, 3, 1, 8, 0))
        await self._drive(notice, [], files_for=notice)
        self.assertEqual(self.build_args, [])


class RealStateFiaLoop(unittest.IsolatedAsyncioTestCase):

    NOTICE_A = main.TrackMapNotice(2026, "A GP", "a", dt(2026, 10, 9, 8, 30))
    NOTICE_B = main.TrackMapNotice(2026, "B GP", "b", dt(2026, 10, 23, 17, 30))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache_dir = Path(tmp.name)
        self.state = main.TrackMapNoticeState()
        self.stop = {"on": False}
        _guard_state(self.state, self.stop)
        self.attempts = []

        def build(year, name, cache_key):
            self.attempts.append((year, name, cache_key))
            if len(self.attempts) > 25 or self.stop["on"]:
                raise asyncio.CancelledError()

        patches = (
            mock.patch.object(settings_store, "get", side_effect=_settings()),
            mock.patch.object(main, "_track_map_notice", self.state),
            mock.patch.object(main, "get_or_start_track_map_build", side_effect=build),
            mock.patch.object(main, "CACHE_DIR", self.cache_dir),
        )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.tasks = []
        self.addAsyncCleanup(self._stop_tasks)

    async def _stop_tasks(self):
        self.stop["on"] = True
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _start(self):
        task = asyncio.create_task(main.track_map_fia_poll_task())
        self.tasks.append(task)
        return task

    async def _settle(self, rounds=30):
        for _ in range(rounds):
            await asyncio.sleep(0)

    async def test_one_attempt_then_blocks_until_the_notice_changes(self):
        self.state.publish(self.NOTICE_A)
        await self._start()
        await self._settle()
        self.assertEqual([a[2] for a in self.attempts], ["a"])
        await asyncio.sleep(0.05)
        self.assertEqual([a[2] for a in self.attempts], ["a"])
        self.state.publish(self.NOTICE_B)
        await self._settle()
        self.assertEqual([a[2] for a in self.attempts], ["a", "b"])

    async def test_idle_without_notice_then_woken_by_the_first_publish(self):
        await self._start()
        await self._settle()
        self.assertEqual(self.attempts, [])
        self.state.publish(self.NOTICE_A)
        await self._settle()
        self.assertEqual([a[2] for a in self.attempts], ["a"])

    async def test_notice_cleared_during_an_attempt_goes_idle(self):
        self.state.publish(self.NOTICE_A)
        original = main.get_or_start_track_map_build
        clear_once = []

        def build(year, name, cache_key):
            original(year, name, cache_key)
            if not clear_once:
                clear_once.append(1)
                self.state.clear()

        with mock.patch.object(main, "get_or_start_track_map_build", side_effect=build):
            await self._start()
            await self._settle()
        self.assertEqual(len(self.attempts), 1)
        self.state.publish(self.NOTICE_B)
        with mock.patch.object(main, "get_or_start_track_map_build", side_effect=build):
            await self._settle()
        self.assertEqual([a[2] for a in self.attempts], ["a", "b"])


class TwoEventLoops(unittest.TestCase):

    def test_notice_state_survives_a_second_event_loop(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        state = main.TrackMapNoticeState()
        stop = {"on": False}
        self.addCleanup(stop.update, on=True)
        _guard_state(state, stop, 2000)
        attempts = []
        notice = main.TrackMapNotice(2026, "A GP", "a", dt(2026, 10, 9, 8, 30))

        def build(year, name, cache_key):
            attempts.append(cache_key)
            if len(attempts) > 200 or stop["on"]:
                raise asyncio.CancelledError()

        async def one_loop():
            before = len(attempts)
            state.publish(None)
            state.publish(notice)
            task = asyncio.create_task(main.track_map_fia_poll_task())
            await asyncio.sleep(0.3)
            stop["on"] = True
            task.cancel()
            results = await asyncio.gather(task, return_exceptions=True)
            stop["on"] = False
            return len(attempts) - before, results

        with mock.patch.object(main, "_sched_num", _fractional_settings(pollErrorRecoverySeconds=0.05)), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(main, "CACHE_DIR", Path(tmp.name)), \
             mock.patch.object(main, "get_or_start_track_map_build", side_effect=build):
            first = asyncio.run(one_loop())
            second = asyncio.run(one_loop())
            third = asyncio.run(one_loop())
        self.assertEqual([c for c, _ in (first, second, third)], [1, 1, 1])
        self.assertEqual([r for _, r in (first, second, third)], [[None]] * 3)


class HandOff(unittest.IsolatedAsyncioTestCase):

    INTERVAL = 0.3

    async def _until(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail("condition not reached in time")
            await asyncio.sleep(0.01)

    async def test_calendar_flip_drives_fia_attempts_until_files_appear_then_clears(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cache_dir = Path(tmp.name)
        now = dt(2026, 10, 6, 11, 0)
        state = main.TrackMapNoticeState()
        stop = {"on": False}
        _guard_state(state, stop)
        session = {"start": now + timedelta(days=3)}
        event = _event("Test GP", [])
        attempts = []

        def next_session(year, at=None):
            if stop["on"]:
                raise _Runaway("calendar loop did not stop")
            return (event, session["start"])

        def build(year, name, cache_key):
            attempts.append(time.monotonic())
            if len(attempts) > 200:
                raise asyncio.CancelledError()

        class FixedNow(datetime):
            @classmethod
            def now(cls, tz=None):
                return now

        settings = _fractional_settings(trackMapDiscoveryDailyIntervalSeconds=0.05,
                                        trackMapDiscoveryHourlyIntervalSeconds=self.INTERVAL,
                                        pollErrorRecoverySeconds=0.05)
        with mock.patch.object(main, "_sched_num", settings), \
             mock.patch.object(main, "datetime", FixedNow), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(main, "CACHE_DIR", cache_dir), \
             mock.patch.object(main, "get_or_start_track_map_build", side_effect=build), \
             mock.patch.object(document_service, "_next_session", side_effect=next_session), \
             mock.patch.object(event_key_service, "resolve_event",
                               side_effect=lambda y, n, at=None: {"cache_key": "test-gp"}):
            calendar = asyncio.create_task(main.track_map_calendar_poll_task())
            fia = asyncio.create_task(main.track_map_fia_poll_task())
            try:
                await asyncio.sleep(3 * 0.05 + 0.2)
                self.assertIsNone(state.current)
                self.assertEqual(attempts, [])

                flipped = time.monotonic()
                session["start"] = now + timedelta(hours=23)
                await self._until(lambda: len(attempts) >= 3)
                self.assertIsNotNone(state.current)
                self.assertEqual(state.current.cache_key, "test-gp")
                self.assertLess(attempts[0] - flipped, self.INTERVAL * 0.8)
                gaps = [b - a for a, b in zip(attempts, attempts[1:])]
                self.assertTrue(all(g >= self.INTERVAL * 0.8 for g in gaps), gaps)
                self.assertTrue(all(g < self.INTERVAL * 3 for g in gaps), gaps)

                event_dir = cache_dir / "2026" / "test-gp"
                event_dir.mkdir(parents=True)
                (event_dir / "trackMap.svg").write_text("<svg/>")
                (event_dir / "trackMetadata.json").write_text("{}")
                await asyncio.sleep(self.INTERVAL * 1.5)
                settled = len(attempts)
                await asyncio.sleep(self.INTERVAL * 3)
                self.assertEqual(len(attempts), settled)
                self.assertIsNotNone(state.current)

                session["start"] = now + timedelta(days=14)
                await self._until(lambda: state.current is None)
                await asyncio.sleep(self.INTERVAL * 2)
                self.assertEqual(len(attempts), settled)
            finally:
                stop["on"] = True
                for task in (calendar, fia):
                    task.cancel()
                results = await asyncio.gather(calendar, fia, return_exceptions=True)
        self.assertEqual(results, [None, None])
        self.assertIsNone(state.current)


class LifespanWiring(unittest.IsolatedAsyncioTestCase):

    async def test_lifespan_starts_and_cancels_both_track_map_tasks(self):
        started = []
        finished = []

        def make(name):
            async def forever():
                started.append(name)
                try:
                    await asyncio.sleep(3600)
                except asyncio.CancelledError:
                    finished.append(name)
                    raise
            return forever

        with mock.patch("app.main.kill_orphan_ffmpeg"), \
             mock.patch.object(main, "_sweep_tmp_dir", return_value=0), \
             mock.patch.object(main, "live_session_monitor", side_effect=make("live")), \
             mock.patch.object(main, "schedule_self_heal", side_effect=make("heal")), \
             mock.patch.object(main, "tmp_sweep_task", side_effect=make("sweep")), \
             mock.patch.object(main, "track_map_calendar_poll_task", side_effect=make("calendar")), \
             mock.patch.object(main, "track_map_fia_poll_task", side_effect=make("fia")):
            async with main.lifespan(main.app):
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                self.assertIn("calendar", started)
                self.assertIn("fia", started)

        self.assertIn("calendar", finished)
        self.assertIn("fia", finished)


class LifespanClearsNotice(unittest.IsolatedAsyncioTestCase):

    async def test_shutdown_leaves_no_notice_behind(self):
        state = main.TrackMapNoticeState()
        state.publish(main.TrackMapNotice(2026, "A GP", "a", dt(2026, 10, 9, 8, 30)))

        async def forever():
            await asyncio.sleep(3600)

        with mock.patch("app.main.kill_orphan_ffmpeg"), \
             mock.patch.object(main, "_sweep_tmp_dir", return_value=0), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(main, "live_session_monitor", side_effect=forever), \
             mock.patch.object(main, "schedule_self_heal", side_effect=forever), \
             mock.patch.object(main, "tmp_sweep_task", side_effect=forever), \
             mock.patch.object(main, "track_map_calendar_poll_task", side_effect=forever), \
             mock.patch.object(main, "track_map_fia_poll_task", side_effect=forever):
            async with main.lifespan(main.app):
                await asyncio.sleep(0)
        self.assertIsNone(state.current)


if __name__ == "__main__":
    unittest.main()
