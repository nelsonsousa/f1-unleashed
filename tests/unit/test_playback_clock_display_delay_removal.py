"""Playback clock display delay removal."""
import unittest
from datetime import datetime, timedelta, timezone

from app.processing.clock import PlaybackClock, ClockState


class DisplayTimeMatchesStartTimeAtConstruction(unittest.TestCase):
    def test_display_time_equals_start_time_immediately_after_construction(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        clock = PlaybackClock(start)
        self.assertEqual(clock.display_time, start)
        self.assertEqual(clock.current_time, start)

    def test_offset_seconds_is_zero_immediately_after_construction(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        clock = PlaybackClock(start)
        self.assertEqual(clock.offset_seconds, 0.0)

    def test_constructor_accepts_no_second_positional_argument(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        with self.assertRaises(TypeError):
            PlaybackClock(start, 5000)


class SeekToRoundTripsExactly(unittest.TestCase):

    def test_seek_to_sets_display_time_to_exactly_the_requested_value(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        clock = PlaybackClock(start)
        target = start + timedelta(minutes=37, seconds=12)
        clock.seek_to(target)
        self.assertEqual(clock.display_time, target)
        self.assertEqual(clock.current_time, target)

    def test_seek_to_offset_zero_returns_to_start_time(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        clock = PlaybackClock(start)
        clock.seek_to(start + timedelta(minutes=10))
        clock.seek_to_offset(0)
        self.assertEqual(clock.display_time, start)
        self.assertEqual(clock.offset_seconds, 0.0)

    def test_seek_to_offset_matches_requested_offset(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        clock = PlaybackClock(start)
        clock.seek_to_offset(90.0)
        self.assertEqual(clock.display_time, start + timedelta(seconds=90))
        self.assertAlmostEqual(clock.offset_seconds, 90.0, places=6)


class TickAdvancesDisplayTimeDirectly(unittest.TestCase):

    def test_tick_while_playing_advances_display_time_by_speed_times_elapsed(self):
        import time as time_module
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        clock = PlaybackClock(start)
        clock.speed = 2.0
        clock.play()
        clock._last_tick_real = time_module.monotonic() - 3.0
        result = clock.tick()
        expected = start + timedelta(seconds=6)
        self.assertAlmostEqual(
            (result - expected).total_seconds(), 0.0, places=1)
        self.assertAlmostEqual(
            (clock.display_time - expected).total_seconds(), 0.0, places=1)

    def test_tick_while_paused_does_not_advance(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        clock = PlaybackClock(start)
        self.assertEqual(clock.state, ClockState.PAUSED)
        result = clock.tick()
        self.assertEqual(result, start)
        self.assertEqual(clock.display_time, start)


if __name__ == "__main__":
    unittest.main()
