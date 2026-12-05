"""Gkhodtr2 audio edge interpolation."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app import settings as settings_store
import app.processing.session as session_mod
from app.processing.session import (
    SessionEngine, AUDIO_EDGE_STALE_S, AUDIO_EDGE_STEP_SLACK_S,
)

START = datetime(2026, 10, 4, 13, 0, 0, tzinfo=timezone.utc)
T0_WALL_S = 1_800_000_000.0


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class AudioEdgeInterpolationTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name)
        self.sfile = self.path / "settings.json"
        for p in (
            mock.patch.object(settings_store, "SETTINGS_FILE", self.sfile),
            mock.patch.object(settings_store, "DATA_HOME", self.path),
            mock.patch.object(settings_store, "_cache", None),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.engine = SessionEngine(self.path, "s")
        self.engine._start_time = START

    def _segment_history(self, last_growth=5.12):
        self._write_poll(600.0 - last_growth - 5.12, wall_s=T0_WALL_S - 10.26)
        self._write_poll(600.0 - last_growth - 2.56, wall_s=T0_WALL_S - 7.7)
        self._write_poll(600.0 - last_growth, wall_s=T0_WALL_S - 5.13)
        self._write_poll(600.0)

    def _set_steady_poll(self, seconds):
        self.sfile.write_text(json.dumps({"audioPdtTracker": {"steadyPollSeconds": seconds}}))
        settings_store._cache = None

    def _write_poll(self, edge_s, wall_s=T0_WALL_S, with_wall=True):
        edge = START.timestamp() + edge_s
        rec = {"edge_pdt_utc": _iso(datetime.fromtimestamp(edge, tz=timezone.utc))}
        if with_wall:
            rec["wall_ms"] = int(wall_s * 1000)
        with open(self.path / "pdt_map.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")

    def _edge_at(self, wall_s):
        with mock.patch.object(session_mod.time, "time", return_value=wall_s):
            return self.engine._audio_edge_offset()

    def test_edge_at_poll_instant_equals_polled_edge(self):
        self._write_poll(600.0)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S), 600.0, places=2)

    def test_edge_advances_between_polls_on_growth_evidence(self):
        self._segment_history()
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 602.56, places=6)

    def test_edge_without_growth_history_is_the_polled_edge(self):
        self._write_poll(600.0)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 600.0, places=6)

    def test_edge_increases_once_a_unit_has_elapsed(self):
        self._segment_history()
        a = self._edge_at(T0_WALL_S + 1.0)
        b = self._edge_at(T0_WALL_S + 3.0)
        self.assertGreater(b, a)

    def test_edge_advance_is_capped_at_last_observed_growth(self):
        self._segment_history(last_growth=2.56)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 602.56, places=6)

    def test_cap_does_not_follow_steady_poll_seconds(self):
        self._set_steady_poll(3.0)
        self._segment_history()
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 602.56, places=6)

    def test_step_waits_for_slack_after_a_unit(self):
        self._segment_history()
        self.assertAlmostEqual(
            self._edge_at(T0_WALL_S + 2.56 + AUDIO_EDGE_STEP_SLACK_S / 2), 600.0, places=6)
        self.assertAlmostEqual(
            self._edge_at(T0_WALL_S + 2.56 + AUDIO_EDGE_STEP_SLACK_S + 0.01), 602.56, places=6)

    def test_malformed_and_edgeless_history_lines_are_skipped(self):
        with open(self.path / "pdt_map.jsonl", "a") as f:
            f.write("2.56, \"edge_pdt_utc\": oops}\n")
            f.write(json.dumps({"wall_ms": int((T0_WALL_S - 12.0) * 1000)}) + "\n")
            f.write("7\n")
        self._segment_history()
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 602.56, places=6)

    def test_edge_without_wall_ms_is_the_polled_edge(self):
        self._write_poll(600.0, with_wall=False)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 30.0), 600.0, places=2)

    def test_edge_without_wall_ms_does_not_go_below_an_earlier_edge(self):
        self._segment_history()
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 602.56, places=6)
        self._write_poll(601.0, with_wall=False)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.1), 602.56, places=6)

    def test_edge_does_not_go_back_when_wall_ms_is_in_the_future(self):
        self._write_poll(600.0)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S - 2.0), 600.0, places=2)

    def test_edge_is_none_beyond_stale_bound(self):
        self._write_poll(600.0)
        self.assertIsNone(self._edge_at(T0_WALL_S + AUDIO_EDGE_STALE_S + 0.5))

    def test_edge_never_regresses_when_new_poll_lands(self):
        self._segment_history()
        before = self._edge_at(T0_WALL_S + 4.0)
        self.assertAlmostEqual(before, 602.56, places=6)
        self._write_poll(600.0, wall_s=T0_WALL_S + 4.1)
        after = self._edge_at(T0_WALL_S + 4.2)
        self.assertGreaterEqual(after, before)

    def test_edge_none_without_pdt_map(self):
        self.assertIsNone(self._edge_at(T0_WALL_S))

    def test_edge_none_without_start_time(self):
        self._write_poll(600.0)
        self.engine._start_time = None
        self.assertIsNone(self._edge_at(T0_WALL_S))

    def test_edge_none_when_pdt_map_is_empty(self):
        (self.path / "pdt_map.jsonl").write_text("\n")
        self.assertIsNone(self._edge_at(T0_WALL_S))

    def test_edge_none_when_pdt_map_cannot_be_read(self):
        (self.path / "pdt_map.jsonl").mkdir()
        self.assertIsNone(self._edge_at(T0_WALL_S))


class AudioEdgeBoundedEstimateTests(unittest.TestCase):
    """Audio edge bounded estimate tests."""

    setUp = AudioEdgeInterpolationTests.setUp
    _write_poll = AudioEdgeInterpolationTests._write_poll
    _edge_at = AudioEdgeInterpolationTests._edge_at

    def _history(self, points):
        for edge_s, wall_offset_s in points:
            self._write_poll(edge_s, wall_s=T0_WALL_S + wall_offset_s)

    def _segment_history(self):
        self._history([(592.32, -10.26), (594.88, -5.13), (600.0, 0.0)])

    def test_stall_freezes_edge_at_polled_value(self):
        self._history([(600.0, -5.13), (600.0, 0.0)])
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 600.0, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 600.0, places=6)

    def test_advance_steps_by_observed_unit_and_stops_after_one_unit(self):
        self._segment_history()
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 2.0), 600.0, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 602.56, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 6.0), 602.56, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 602.56, places=6)

    def test_short_poll_does_not_drop_edge_or_claim_past_observed_unit(self):
        self._segment_history()
        before = self._edge_at(T0_WALL_S + 4.0)
        self.assertLessEqual(before, 602.56 + 1e-6)
        self._write_poll(602.56, wall_s=T0_WALL_S + 4.1)
        after = self._edge_at(T0_WALL_S + 4.2)
        self.assertGreaterEqual(after, before)

    def test_edge_is_monotone_over_bursty_polls(self):
        self._history([(594.88, -5.13), (600.0, 0.0)])
        growths = [5.12, 2.56, 7.68, 0.0, 5.12, 2.56, 0.0, 5.12]
        intervals = [5.13, 5.13, 5.13, 5.13, 4.0, 5.2, 5.13, 5.13]
        edge, wall = 600.0, 0.0
        seen = []
        for g, dt in zip(growths, intervals):
            for k in range(1, int(dt * 10)):
                seen.append(self._edge_at(T0_WALL_S + wall + k / 10.0))
            edge += g
            wall += dt
            self._write_poll(edge, wall_s=T0_WALL_S + wall)
            seen.append(self._edge_at(T0_WALL_S + wall))
        self.assertNotIn(None, seen)
        drops = [(a, b) for a, b in zip(seen, seen[1:]) if b < a - 1e-9]
        self.assertEqual(drops, [])

    def test_large_write_bursts_give_no_advance_inside_stale_window(self):
        self._history([(567.23, -5.13), (600.0, 0.0)])
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 600.0, places=6)


class AudioEdgeOneUnitCapTests(unittest.TestCase):
    """Audio edge one unit cap tests."""

    setUp = AudioEdgeInterpolationTests.setUp
    _write_poll = AudioEdgeInterpolationTests._write_poll
    _edge_at = AudioEdgeInterpolationTests._edge_at
    _history = AudioEdgeBoundedEstimateTests._history

    def test_late_poll_after_three_unit_growth_claims_one_unit(self):
        self._history([(589.76, -10.26), (592.32, -5.13), (600.0, 0.0)])
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 6.0), 602.56, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 602.56, places=6)

    def test_claim_never_exceeds_polled_edge_by_more_than_one_unit(self):
        self._history([(597.44, -5.13), (600.0, 0.0)])
        growths = [5.12, 7.68, 0.0, 5.12, 7.68, 2.56]
        intervals = [5.13, 8.12, 8.4, 5.13, 8.9, 5.13]
        edge, wall = 600.0, 0.0
        worst = 0.0
        for g, dt in zip(growths, intervals):
            for k in range(1, int(dt * 10)):
                worst = max(worst, self._edge_at(T0_WALL_S + wall + k / 10.0) - edge)
            edge += g
            wall += dt
            self._write_poll(edge, wall_s=T0_WALL_S + wall)
        self.assertLessEqual(worst, 2.56 + 1e-6)

    def test_jitter_in_history_does_not_become_wall_clock_interpolation(self):
        self._history([(567.199, -10.26), (567.2, -5.13), (600.0, 0.0)])
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 600.0, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 600.0, places=6)

    def test_jittered_last_growth_gives_no_advance(self):
        self._history([(594.88, -10.26), (599.999, -5.13), (600.0, 0.0)])
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 600.0, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 600.0, places=6)

    def test_sub_second_growth_gives_no_advance(self):
        self._history([(599.0, -10.26), (599.5, -5.13), (600.0, 0.0)])
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 3.0), 600.0, places=6)

    def test_smallest_real_unit_still_advances(self):
        self._history([(596.42, -10.26), (598.21, -5.13), (600.0, 0.0)])
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 2.1), 601.79, places=6)
        self.assertAlmostEqual(self._edge_at(T0_WALL_S + 8.5), 601.79, places=6)


if __name__ == "__main__":
    unittest.main()
