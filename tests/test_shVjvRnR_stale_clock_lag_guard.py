import unittest
from datetime import datetime, timedelta

from app.processing.file_reader import RawLine
from app.processing.stream_normalizer import PROVISIONAL_STREAM_LAG_S, StreamNormalizer


def _dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _ec(utc, envelope):
    return RawLine("ExtrapolatedClock", {"Utc": utc, "_kf": True}, _dt(envelope))


def _hb(envelope, n=1):
    return RawLine("Heartbeat", {"n": n}, _dt(envelope))


class StaleClockDoesNotLockLag(unittest.TestCase):
    def test_provisional_constant_is_nonzero_and_in_fresh_range(self):
        self.assertGreater(PROVISIONAL_STREAM_LAG_S, 2.0)
        self.assertLess(PROVISIONAL_STREAM_LAG_S, 2.5)

    def test_late_join_stale_snapshot_clock_then_fresh_clock(self):
        norm = StreamNormalizer()
        out = norm.process_line(_ec("2026-10-04T08:23:20.000Z", "2026-10-04T08:33:00.000Z"))
        self.assertEqual(norm.stream_lag_s, PROVISIONAL_STREAM_LAG_S)
        out += norm.process_line(_hb("2026-10-04T08:33:10.000Z"))
        out += norm.process_line(_ec("2026-10-04T08:33:57.800Z", "2026-10-04T08:34:00.000Z"))
        self.assertAlmostEqual(norm.stream_lag_s, 2.2)
        out += norm.process_line(_hb("2026-10-04T08:34:10.000Z", 2))
        hb = [m for m in out + norm.flush() if m.topic == "Heartbeat"]
        before = _dt("2026-10-04T08:33:10.000Z") - timedelta(seconds=PROVISIONAL_STREAM_LAG_S)
        self.assertEqual([m.utc_timestamp for m in hb], [before, _dt("2026-10-04T08:34:07.800Z")])

    def test_transition_step_is_only_the_lag_difference(self):
        norm = StreamNormalizer()
        norm.process_line(_ec("2026-10-04T08:23:20.000Z", "2026-10-04T08:33:00.000Z"))
        out = norm.process_line(_hb("2026-10-04T08:33:10.000Z", 1))
        out += norm.process_line(_ec("2026-10-04T08:33:57.800Z", "2026-10-04T08:34:00.000Z"))
        out += norm.process_line(_hb("2026-10-04T08:34:00.100Z", 2))
        hb = [m for m in out + norm.flush() if m.topic == "Heartbeat"]
        envelope_gap = 50.1
        dated_gap = (hb[1].utc_timestamp - hb[0].utc_timestamp).total_seconds()
        self.assertAlmostEqual(envelope_gap - dated_gap, 2.2 - PROVISIONAL_STREAM_LAG_S, places=6)
        self.assertLess(abs(envelope_gap - dated_gap), 0.5)

    def test_stale_clocks_never_lock_without_a_fresh_one(self):
        norm = StreamNormalizer()
        for minute in (2, 3, 4):
            norm.process_line(_ec("2026-10-04T08:00:00.000Z", f"2026-10-04T08:0{minute}:00.000Z"))
        self.assertEqual(norm.stream_lag_s, PROVISIONAL_STREAM_LAG_S)

    def test_no_clock_at_all_keeps_lag_zero(self):
        norm = StreamNormalizer()
        norm.process_line(_hb("2026-10-04T08:33:10.000Z"))
        self.assertEqual(norm.stream_lag_s, 0.0)

    def test_old_archive_with_large_legitimate_offset_still_locks(self):
        norm = StreamNormalizer()
        norm.process_line(_ec("2026-06-28T10:00:31.908Z", "2026-06-28T10:00:00.000Z"))
        self.assertAlmostEqual(norm.stream_lag_s, -31.908)

    def test_locked_lag_is_not_changed_by_later_fresh_or_stale_clock(self):
        norm = StreamNormalizer()
        norm.process_line(_ec("2026-10-04T08:33:57.800Z", "2026-10-04T08:34:00.000Z"))
        norm.process_line(_ec("2026-10-04T09:00:00.000Z", "2026-10-04T09:00:03.000Z"))
        norm.process_line(_ec("2026-10-04T07:00:00.000Z", "2026-10-04T09:10:00.000Z"))
        self.assertAlmostEqual(norm.stream_lag_s, 2.2)
