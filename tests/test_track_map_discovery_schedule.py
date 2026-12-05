import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from app import main
from app.services import document_service

UTC = timezone.utc
DAY = 86400
HOUR = 3600
MARGIN = getattr(main, "CALENDAR_POLL_MARGIN_SECONDS", 1)


def decide(now, start, cap=DAY, hourly=HOUR):
    return main._calendar_poll_decision(now, start, cap, hourly)


def dt(*a, **k):
    return datetime(*a, tzinfo=UTC, **k)


class CalendarPollDecision(unittest.TestCase):

    def test_more_than_24h_sleeps_to_the_session_time_of_day(self):
        now = dt(2026, 10, 6, 11, 0)
        d = decide(now, dt(2026, 10, 9, 8, 30))
        self.assertFalse(d.within_24h)
        self.assertEqual(now + timedelta(seconds=d.sleep_seconds), dt(2026, 10, 7, 8, 30, MARGIN))

    def test_same_day_anchor_when_session_time_is_still_ahead_today(self):
        now = dt(2026, 10, 6, 7, 0)
        d = decide(now, dt(2026, 10, 9, 8, 30))
        self.assertEqual(now + timedelta(seconds=d.sleep_seconds), dt(2026, 10, 6, 8, 30, MARGIN))

    def test_now_exactly_on_the_anchor_goes_to_the_next_day(self):
        now = dt(2026, 10, 6, 8, 30)
        d = decide(now, dt(2026, 10, 9, 8, 30))
        self.assertEqual(d.sleep_seconds, DAY)

    def test_exactly_24h_away_is_within_and_hourly(self):
        d = decide(dt(2026, 10, 8, 8, 30), dt(2026, 10, 9, 8, 30))
        self.assertTrue(d.within_24h)
        self.assertEqual(d.sleep_seconds, HOUR)

    def test_one_second_over_24h_is_not_within(self):
        now = dt(2026, 10, 8, 8, 29, 59)
        d = decide(now, dt(2026, 10, 9, 8, 30))
        self.assertFalse(d.within_24h)
        self.assertEqual(d.sleep_seconds, 1 + MARGIN)

    def test_wake_slightly_early_still_lands_inside_the_window(self):
        start = dt(2026, 10, 9, 8, 30)
        now = dt(2026, 10, 8, 8, 29, 59, 700000)
        d = decide(now, start)
        woke = now + timedelta(seconds=d.sleep_seconds)
        self.assertTrue(decide(woke, start).within_24h)

    def test_session_starting_exactly_now_is_within(self):
        now = dt(2026, 10, 9, 8, 30)
        d = decide(now, now)
        self.assertTrue(d.within_24h)
        self.assertEqual(d.sleep_seconds, HOUR)

    def test_within_24h_uses_the_hourly_argument(self):
        d = decide(dt(2026, 10, 9, 0, 0), dt(2026, 10, 9, 8, 30), hourly=900)
        self.assertEqual(d.sleep_seconds, 900)

    def test_no_future_session_sleeps_the_cap_and_is_not_within(self):
        d = decide(dt(2026, 10, 6, 11, 0), None, cap=7200)
        self.assertEqual(d, main.CalendarPollDecision(7200, False))

    def test_sleep_is_capped(self):
        d = decide(dt(2026, 10, 6, 11, 0), dt(2026, 10, 9, 8, 30), cap=3 * HOUR)
        self.assertEqual(d.sleep_seconds, 3 * HOUR)

    def test_midnight_session(self):
        now = dt(2026, 10, 6, 11, 0)
        d = decide(now, dt(2026, 10, 9, 0, 0))
        self.assertEqual(now + timedelta(seconds=d.sleep_seconds), dt(2026, 10, 7, 0, 0, MARGIN))

    def test_late_evening_session(self):
        now = dt(2026, 10, 6, 11, 0)
        d = decide(now, dt(2026, 10, 9, 23, 59))
        self.assertEqual(now + timedelta(seconds=d.sleep_seconds), dt(2026, 10, 6, 23, 59, MARGIN))

    def test_month_boundary(self):
        now = dt(2026, 10, 30, 12, 0)
        d = decide(now, dt(2026, 11, 3, 6, 0))
        self.assertEqual(now + timedelta(seconds=d.sleep_seconds), dt(2026, 10, 31, 6, 0, MARGIN))

    def test_year_boundary(self):
        now = dt(2026, 12, 31, 12, 0)
        d = decide(now, dt(2027, 1, 3, 6, 0))
        self.assertEqual(now + timedelta(seconds=d.sleep_seconds), dt(2027, 1, 1, 6, 0, MARGIN))

    def test_session_moved_earlier_into_window_is_seen_at_next_wake(self):
        now = dt(2026, 10, 6, 11, 0)
        before = decide(now, dt(2026, 10, 12, 8, 30))
        after = decide(now, dt(2026, 10, 7, 8, 30))
        self.assertFalse(before.within_24h)
        self.assertTrue(after.within_24h)
        self.assertLessEqual(before.sleep_seconds, DAY)

    def test_session_moved_later_is_seen_at_next_wake(self):
        now = dt(2026, 10, 8, 9, 30)
        self.assertTrue(decide(now, dt(2026, 10, 9, 8, 30)).within_24h)
        self.assertFalse(decide(now, dt(2026, 10, 10, 8, 30)).within_24h)


class ExactTimeOfDay(unittest.TestCase):

    SECONDS = (0, 1, 2, 30, 59)
    MICROS = (0, 250000, 999999)

    def _first_within_wake(self, start):
        now = dt(2026, 10, 6, 11, 0)
        for _ in range(10):
            d = decide(now, start)
            if d.within_24h:
                return now
            now = now + timedelta(seconds=d.sleep_seconds)
        self.fail("never within 24h")

    def test_first_check_lands_within_one_second_after_t_minus_24h(self):
        for seconds in self.SECONDS:
            for micro in self.MICROS:
                with self.subTest(seconds=seconds, micro=micro):
                    start = dt(2026, 10, 9, 8, 30, seconds, micro)
                    wake = self._first_within_wake(start)
                    offset = wake - (start - timedelta(hours=24))
                    self.assertGreaterEqual(offset, timedelta(0))
                    self.assertLessEqual(offset, timedelta(seconds=1))

    def test_the_wake_before_the_first_check_is_a_day_earlier(self):
        for seconds in self.SECONDS:
            with self.subTest(seconds=seconds):
                start = dt(2026, 10, 9, 8, 30, seconds)
                wake = self._first_within_wake(start)
                before = decide(wake - timedelta(hours=24), start)
                self.assertFalse(before.within_24h)

    def test_anchor_keeps_seconds_and_microseconds_of_the_session(self):
        now = dt(2026, 10, 6, 11, 0)
        start = dt(2026, 10, 9, 8, 30, 30, 500000)
        self.assertEqual(main._next_poll_instant(now, start), dt(2026, 10, 7, 8, 30, 30, 500000))
        self.assertEqual(main._next_poll_instant(dt(2026, 10, 6, 8, 0), start),
                         dt(2026, 10, 6, 8, 30, 30, 500000))
        self.assertEqual(main._next_poll_instant(dt(2026, 10, 6, 8, 30, 30, 500000), start),
                         dt(2026, 10, 7, 8, 30, 30, 500000))


class NextPollInstant(unittest.TestCase):

    def test_uses_the_session_hour_and_minute_strictly_after_now(self):
        now = dt(2026, 10, 6, 11, 0, 5)
        self.assertEqual(main._next_poll_instant(now, dt(2026, 10, 9, 8, 30)),
                         dt(2026, 10, 7, 8, 30))
        self.assertEqual(main._next_poll_instant(dt(2026, 10, 6, 8, 29), dt(2026, 10, 9, 8, 30)),
                         dt(2026, 10, 6, 8, 30))
        self.assertEqual(main._next_poll_instant(dt(2026, 10, 6, 8, 30), dt(2026, 10, 9, 8, 30)),
                         dt(2026, 10, 7, 8, 30))


class FiaPollDecision(unittest.TestCase):

    def _notice(self):
        return main.TrackMapNotice(2026, "Test GP", "test", dt(2026, 10, 9, 8, 30))

    def test_attempts_only_with_notice_and_missing_files(self):
        self.assertTrue(main._fia_poll_should_attempt(self._notice(), False))
        self.assertFalse(main._fia_poll_should_attempt(self._notice(), True))
        self.assertFalse(main._fia_poll_should_attempt(None, False))
        self.assertFalse(main._fia_poll_should_attempt(None, True))


class NoticeState(unittest.IsolatedAsyncioTestCase):

    def _n(self, key="a", start=None):
        return main.TrackMapNotice(2026, "GP " + key, key, start or dt(2026, 10, 9, 8, 30))

    async def test_publish_new_identity_signals_and_snapshot_clears(self):
        s = main.TrackMapNoticeState()
        s.publish(self._n())
        await asyncio.wait_for(s.wait_change(None), 1)
        self.assertEqual(s.snapshot(), self._n())
        await asyncio.wait_for(s.wait_change(0.01), 1)

    async def test_publish_same_identity_with_new_session_start_does_not_signal(self):
        s = main.TrackMapNoticeState()
        s.publish(self._n())
        s.snapshot()
        s.publish(self._n(start=dt(2026, 10, 9, 12, 30)))
        self.assertEqual(s.current.session_start, dt(2026, 10, 9, 12, 30))
        self.assertFalse(s._changed.is_set())

    async def test_clear_signals_once_and_clearing_again_does_not(self):
        s = main.TrackMapNoticeState()
        s.publish(self._n())
        s.snapshot()
        s.clear()
        self.assertTrue(s._changed.is_set())
        s.snapshot()
        s.clear()
        self.assertFalse(s._changed.is_set())
        self.assertIsNone(s.current)

    async def test_event_change_signals(self):
        s = main.TrackMapNoticeState()
        s.publish(self._n("a"))
        s.snapshot()
        s.publish(self._n("b"))
        self.assertTrue(s._changed.is_set())

    async def test_wait_change_times_out_without_raising(self):
        s = main.TrackMapNoticeState()
        await asyncio.wait_for(s.wait_change(0.01), 1)

    async def test_wait_change_blocks_until_a_change_is_published(self):
        s = main.TrackMapNoticeState()
        waiter = asyncio.create_task(s.wait_change(None))
        await asyncio.sleep(0.05)
        self.assertFalse(waiter.done())
        s.publish(self._n())
        await asyncio.wait_for(waiter, 1)

    async def test_wait_change_does_not_return_before_its_timeout(self):
        s = main.TrackMapNoticeState()
        waiter = asyncio.create_task(s.wait_change(0.3))
        await asyncio.sleep(0.05)
        self.assertFalse(waiter.done())
        await asyncio.wait_for(waiter, 2)

    async def test_each_part_of_the_event_identity_signals_a_change(self):
        base = main.TrackMapNotice(2026, "GP", "key", dt(2026, 10, 9, 8, 30))
        variants = [base._replace(year=2027), base._replace(event_name="Other GP"),
                    base._replace(cache_key="other-key")]
        for variant in variants:
            with self.subTest(variant=variant):
                s = main.TrackMapNoticeState()
                s.publish(base)
                s.snapshot()
                s.publish(variant)
                self.assertTrue(s._changed.is_set())


class NextSession(unittest.TestCase):

    def _store(self, events):
        return {"events": events}

    def _ev(self, name, starts, year=2026, status="active"):
        return {"year": year, "event_name": name, "status": status,
                "sessions": [{"start_utc": s.isoformat(), "end_utc": None} for s in starts]}

    def _run(self, stores, now, year=2026):
        with mock.patch.object(document_service, "_load_calendar_store",
                               side_effect=lambda y: stores.get(y, {"events": []})):
            return document_service._next_session(year, now)

    def test_picks_earliest_session_strictly_after_now_across_events(self):
        a = self._ev("A", [dt(2026, 10, 9, 8, 30), dt(2026, 10, 9, 12, 30)])
        b = self._ev("B", [dt(2026, 10, 23, 17, 30)])
        ev, start = self._run({2026: self._store([b, a])}, dt(2026, 10, 9, 9, 0))
        self.assertEqual((ev["event_name"], start), ("A", dt(2026, 10, 9, 12, 30)))

    def test_session_starting_exactly_now_is_not_next(self):
        a = self._ev("A", [dt(2026, 10, 9, 8, 30), dt(2026, 10, 9, 12, 30)])
        ev, start = self._run({2026: self._store([a])}, dt(2026, 10, 9, 8, 30))
        self.assertEqual(start, dt(2026, 10, 9, 12, 30))

    def test_skips_inactive_and_other_year_events(self):
        a = self._ev("A", [dt(2026, 10, 9, 8, 30)], status="cancelled")
        b = self._ev("B", [dt(2026, 10, 10, 8, 30)], year=2025)
        c = self._ev("C", [dt(2026, 10, 20, 8, 30)])
        ev, start = self._run({2026: self._store([a, b, c])}, dt(2026, 10, 1))
        self.assertEqual(ev["event_name"], "C")

    def test_falls_through_to_next_year(self):
        d = self._ev("D", [dt(2027, 3, 1, 4, 0)], year=2027)
        ev, start = self._run({2026: self._store([]), 2027: self._store([d])}, dt(2026, 12, 31))
        self.assertEqual((ev["event_name"], start), ("D", dt(2027, 3, 1, 4, 0)))

    def test_none_when_nothing_ahead(self):
        a = self._ev("A", [dt(2026, 3, 1)])
        self.assertIsNone(self._run({2026: self._store([a])}, dt(2026, 10, 1)))

    def test_default_now_is_used(self):
        with mock.patch.object(document_service, "_load_calendar_store",
                               return_value={"events": []}):
            self.assertIsNone(document_service._next_session(2026))

    def test_default_now_is_utc_aware_and_finds_a_far_future_session(self):
        far = self._ev("Far", [dt(2099, 1, 1, 8, 0)], year=2098)
        ev, start = self._run({2098: self._store([far])}, None, year=2098)
        self.assertEqual(start, dt(2099, 1, 1, 8, 0))

    def test_next_session_is_the_first_session_of_a_multi_session_event(self):
        sessions = [dt(2026, 10, 9, 8, 30), dt(2026, 10, 9, 12, 30), dt(2026, 10, 10, 8, 30),
                    dt(2026, 10, 10, 14, 0), dt(2026, 10, 11, 13, 0)]
        a = self._ev("A", sessions)
        ev, start = self._run({2026: self._store([a])}, dt(2026, 10, 6, 11, 0))
        self.assertEqual(start, sessions[0])

    def test_next_session_is_a_middle_session_of_a_multi_session_event(self):
        sessions = [dt(2026, 10, 9, 8, 30), dt(2026, 10, 9, 12, 30), dt(2026, 10, 10, 8, 30),
                    dt(2026, 10, 10, 14, 0), dt(2026, 10, 11, 13, 0)]
        a = self._ev("A", sessions)
        for now, expected in ((dt(2026, 10, 9, 9, 0), sessions[1]),
                              (dt(2026, 10, 10, 9, 0), sessions[3])):
            with self.subTest(now=now):
                ev, start = self._run({2026: self._store([a])}, now)
                self.assertEqual((ev["event_name"], start), ("A", expected))

    def test_sessions_given_out_of_order_still_yield_the_earliest(self):
        a = self._ev("A", [dt(2026, 10, 11, 13, 0), dt(2026, 10, 9, 8, 30), dt(2026, 10, 10, 8, 30)])
        ev, start = self._run({2026: self._store([a])}, dt(2026, 10, 1))
        self.assertEqual(start, dt(2026, 10, 9, 8, 30))


if __name__ == "__main__":
    unittest.main()
