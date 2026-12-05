import asyncio
import unittest

from tests.integration import test_RxwUB86b_live_reference_clock as base
from app.processing.clock import PlaybackClock


class _CaptureWithCatchUpState(base._FakeCapture):
    def __init__(self):
        super().__init__()
        self.caught_up = True

    def is_caught_up(self, path):
        return self.caught_up


class _Harness(base._LiveHarness):
    def setUp(self):
        super().setUp()
        self.capture.__class__ = _CaptureWithCatchUpState
        self.capture.caught_up = True

    def live_with_armed_reference(self):
        self.backfill_then_catch_up()
        return self.first_live_row()

    def restart_capture_replaying_backlog(self):
        self.capture.caught_up = False

    def seek_to_live_edge(self, target_s=614.5):
        self.engine._clock = PlaybackClock(base.T0)
        self.at(620.0)
        self.engine._duration = 620.0
        asyncio.run(self.engine._seek(target_s))


class SeekDuringBacklogReplay(_Harness):
    """Seek during backlog replay."""

    def test_seek_to_live_edge_while_not_caught_up_does_not_arm(self):
        self.live_with_armed_reference()
        self.restart_capture_replaying_backlog()
        self.seek_to_live_edge()
        self.assertIsNone(self.engine._ref_arm_rowid)

    def test_replay_rows_after_such_a_seek_do_not_replace_the_reference(self):
        r_s = self.live_with_armed_reference()
        self.restart_capture_replaying_backlog()
        before = self.engine._live_ref_mono
        self.seek_to_live_edge()
        self.at(621.0)
        self.rows(3_000)
        self.engine._live_edge_ms()
        self.assertEqual(self.engine._live_ref_mono, before)
        self.at(630.0)
        self.assertEqual(self.engine._live_edge_ms(), int(round((630.0 - r_s) * 1000)))

    def test_seek_just_inside_tolerance_while_not_caught_up_does_not_arm(self):
        self.live_with_armed_reference()
        self.restart_capture_replaying_backlog()
        self.seek_to_live_edge(613.0)
        self.assertIsNone(self.engine._ref_arm_rowid)

    def test_caught_up_generation_bump_still_arms_after_a_blocked_seek(self):
        self.live_with_armed_reference()
        self.restart_capture_replaying_backlog()
        self.seek_to_live_edge()
        self.at(621.0)
        self.rows(3_000)
        self.engine._live_edge_ms()
        self.capture.caught_up = True
        self.capture.generation = 2
        self.engine._live_edge_ms()
        self.at(622.0)
        self.rows(612_000)
        self.engine._live_edge_ms()
        self.at(700.0)
        self.assertEqual(self.engine._live_edge_ms(), 690_000)


class SeekAfterCatchUp(_Harness):
    """Seek after catch up."""

    def test_seek_to_live_edge_when_caught_up_arms(self):
        self.live_with_armed_reference()
        self.seek_to_live_edge()
        self.assertIsNotNone(self.engine._ref_arm_rowid)

    def test_backward_seek_when_caught_up_does_not_arm(self):
        self.live_with_armed_reference()
        self.seek_to_live_edge(100.0)
        self.assertIsNone(self.engine._ref_arm_rowid)

    def test_backward_seek_while_not_caught_up_does_not_arm(self):
        self.live_with_armed_reference()
        self.restart_capture_replaying_backlog()
        self.seek_to_live_edge(100.0)
        self.assertIsNone(self.engine._ref_arm_rowid)


class NotLiveUnchanged(_Harness):
    """Not live unchanged."""

    def _non_live_seek(self, caught_up):
        self.live_with_armed_reference()
        self.engine._live = False
        self.capture.caught_up = caught_up
        self.seek_to_live_edge()

    def test_non_live_seek_does_not_arm_when_caught_up(self):
        self._non_live_seek(True)
        self.assertIsNone(self.engine._ref_arm_rowid)

    def test_non_live_seek_does_not_arm_when_not_caught_up(self):
        self._non_live_seek(False)
        self.assertIsNone(self.engine._ref_arm_rowid)

    def test_live_engine_without_a_reference_does_not_arm_on_seek(self):
        self.engine._live_ref_mono = None
        self.capture.caught_up = False
        self.seek_to_live_edge()
        self.assertIsNone(self.engine._ref_arm_rowid)


if __name__ == "__main__":
    unittest.main()
