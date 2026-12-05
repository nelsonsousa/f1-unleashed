"""Live edge margin buffer orts6brn."""
import contextlib
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.processing.clock import ClockState
from app.processing.session import SessionEngine


class _FakeConn:
    """Fake conn."""

    def __init__(self, holder):
        self._holder = holder

    def execute(self, _sql, *_args):
        return self

    def fetchone(self):
        if self._holder["max_offset_ms"] is None:
            return None
        return (self._holder["max_offset_ms"],)

    def fetchall(self):
        return []


class _FakeDB:
    """Fake db."""

    def __init__(self, max_offset_ms):
        self._holder = {"max_offset_ms": max_offset_ms}
        self._conn = _FakeConn(self._holder)

    def set_max_offset_ms(self, value):
        self._holder["max_offset_ms"] = value

    def get_state_at(self, offset_ms):
        return {}

    def get_max_rowid(self):
        return 0


def _make_engine(live: bool, max_offset_ms=None) -> SessionEngine:
    """Make engine."""
    engine = SessionEngine(
        session_path=Path("/nonexistent/orts6brn-test-session"),
        session_name="orts6brn-test",
        live=live,
    )
    engine._start_time = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
    engine._live_delay_ms = lambda: 0
    if max_offset_ms is not None:
        engine._db = _FakeDB(max_offset_ms)
    return engine


_MONO_BASE = 1_000_000.0


def _patch_wall_clock_now(start: datetime, elapsed_ms_fn):
    """Patch wall clock now."""
    mock_dt = mock.MagicMock(wraps=datetime)
    mock_dt.now.side_effect = lambda *a, **kw: start + timedelta(
        milliseconds=elapsed_ms_fn())
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch("app.processing.session.datetime", mock_dt))
    stack.enter_context(mock.patch(
        "app.processing.session.time.monotonic",
        side_effect=lambda: _MONO_BASE + elapsed_ms_fn() / 1000.0))
    return stack


class WallClockDrivenCeiling_NoAudio(unittest.TestCase):

    def test_live_edge_ms_equals_wall_clock_minus_live_reference(self):
        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        elapsed_s = 42.7
        wall_ms = int(elapsed_s * 1000)
        data_ms = 999_000
        engine = _make_engine(live=True, max_offset_ms=data_ms)
        engine._start_time = start
        engine._live_ref_mono = _MONO_BASE

        with _patch_wall_clock_now(start, lambda: wall_ms):
            ceiling_ms = engine._live_edge_ms()

        self.assertEqual(
            ceiling_ms, wall_ms,
            f"_live_edge_ms() returned {ceiling_ms}, expected {wall_ms} "
            f"(raw wall-clock elapsed time, {elapsed_s}s after session start) "
            f"-- got a value derived from data_ms ({data_ms}) instead, i.e. "
            f"the wall-clock branch does not exist yet "
            f"(scoping-Orts6BRn-wallclock-playhead.md AC-W1/AC-W6)")


class DataNowMsNoReference(unittest.TestCase):

    def test_returns_none_when_no_live_reference_is_set(self):
        engine = _make_engine(live=True, max_offset_ms=None)
        engine._start_time = None

        self.assertIsNone(engine._data_now_ms())


class WallClockDrivenCeiling_AudioPresent(unittest.TestCase):

    def test_wall_clock_binds_when_audio_is_comfortably_ahead(self):
        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        elapsed_s = 10.0
        wall_ms = int(elapsed_s * 1000)
        audio_edge_s = 300.0
        engine = _make_engine(live=True, max_offset_ms=999_000)
        engine._start_time = start
        engine._live_ref_mono = _MONO_BASE
        engine._audio_edge_offset = lambda: audio_edge_s

        with _patch_wall_clock_now(start, lambda: wall_ms):
            ceiling_ms = engine._live_edge_ms()

        self.assertEqual(
            ceiling_ms, wall_ms,
            f"_live_edge_ms() returned {ceiling_ms}, expected {wall_ms} "
            f"(wall-clock elapsed) with audio comfortably ahead "
            f"(audio_ms=300000) "
            f"(scoping-Orts6BRn-wallclock-playhead.md AC-W2a)")

    def test_audio_binds_when_audio_capture_is_lagging(self):
        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        elapsed_s = 120.0
        wall_ms = int(elapsed_s * 1000)
        audio_edge_s = 20.0
        engine = _make_engine(live=True, max_offset_ms=999_000)
        engine._start_time = start
        engine._live_ref_mono = _MONO_BASE
        engine._audio_edge_offset = lambda: audio_edge_s

        with _patch_wall_clock_now(start, lambda: wall_ms):
            ceiling_ms = engine._live_edge_ms()

        expected_ms = int(audio_edge_s * 1000)
        self.assertEqual(
            ceiling_ms, expected_ms,
            f"_live_edge_ms() returned {ceiling_ms}, expected {expected_ms} "
            f"(audio_ms=20000, no margin) with wall-clock far ahead "
            f"(wall_ms={wall_ms}) "
            f"(2026-08-23 card 132: AUDIO_SKEW_MARGIN_S removed)")


class LiveEdgeMsStaleDataKeepsTheReferenceNoMargin(unittest.TestCase):

    def test_live_edge_ms_is_min_of_reference_and_raw_audio_edge_when_data_stale(self):
        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        audio_edge_s = 300.0
        engine = _make_engine(live=True, max_offset_ms=50_000)
        engine._live_ref_mono = _MONO_BASE
        engine._audio_edge_offset = lambda: audio_edge_s
        engine._last_data_ms = 50_000
        engine._last_data_advance = _MONO_BASE + 400.0 - 31.0

        with _patch_wall_clock_now(start, lambda: 400_000):
            ceiling_ms = engine._live_edge_ms()

        expected_ms = int(audio_edge_s * 1000)
        self.assertFalse(engine._data_live)
        self.assertEqual(
            ceiling_ms, expected_ms,
            f"_live_edge_ms() with stale data returned {ceiling_ms}, expected "
            f"{expected_ms} = min(wall - R = 400000, raw audio edge, no margin) "
            f"(spec 2026-10-06-955 D7: the data term no longer depends on data health)")


class StaleConnectionFallbackEngagesMidSession(unittest.TestCase):

    def test_ceiling_tracks_then_keeps_running_when_data_goes_stale(self):
        from app.processing.clock import PlaybackClock

        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        engine = _make_engine(live=True, max_offset_ms=0)
        engine._live_ref_mono = _MONO_BASE
        engine._clock = PlaybackClock(start)

        fake_mono = [1_000_000.0]
        fake_elapsed_s = [0.0]

        def fake_monotonic():
            return fake_mono[0]

        with mock.patch("time.monotonic", side_effect=fake_monotonic), \
                _patch_wall_clock_now(start, lambda: fake_elapsed_s[0] * 1000):
            for i in range(1, 11):
                fake_mono[0] += 1.0
                fake_elapsed_s[0] += 1.0
                engine._db.set_max_offset_ms(int(fake_elapsed_s[0] * 1000))
                engine._clock.tick()

            with self.subTest("pre-stale: ceiling tracks wall-clock"):
                pre_stale_ceiling_ms = engine._live_edge_ms()
                expected_pre_ms = int(fake_elapsed_s[0] * 1000)
                self.assertEqual(
                    pre_stale_ceiling_ms, expected_pre_ms,
                    f"_live_edge_ms() returned {pre_stale_ceiling_ms} while "
                    f"data was healthy, expected {expected_pre_ms} "
                    f"(raw wall-clock elapsed) -- the wall-clock branch "
                    f"does not exist yet (scoping-Orts6BRn-wallclock-playhead.md AC-W5a)")

            frozen_data_ms = int(fake_elapsed_s[0] * 1000)

            for i in range(35):
                fake_mono[0] += 1.0
                fake_elapsed_s[0] += 1.0
                engine._clock.tick()

            with self.subTest("post-stale: ceiling keeps running at wall - R"):
                post_stale_ceiling_ms = engine._live_edge_ms()
                expected_running_ms = int(fake_elapsed_s[0] * 1000)
                self.assertGreater(expected_running_ms, frozen_data_ms)
                self.assertEqual(
                    post_stale_ceiling_ms, expected_running_ms,
                    f"_live_edge_ms() returned {post_stale_ceiling_ms} once "
                    f"data went stale, expected {expected_running_ms} (wall - R, "
                    f"still running in a silent stream; spec 2026-10-06-955 AC-23)")
                self.assertFalse(engine._data_live)

            with self.subTest("clamp: clock offset snaps down to the ceiling"):
                ceiling_ms = engine._live_edge_ms()
                if ceiling_ms is not None and engine._clock.offset_seconds * 1000 > ceiling_ms:
                    engine._clock.seek_to_offset(ceiling_ms / 1000.0)
                self.assertLessEqual(
                    engine._clock.offset_seconds * 1000, ceiling_ms + 1e-6,
                    f"Clock offset {engine._clock.offset_seconds * 1000}ms was "
                    f"not clamped down to the frozen ceiling {ceiling_ms}ms "
                    f"(scoping-Orts6BRn-wallclock-playhead.md AC-W5c)")


class SeekDoesNotDoubleBufferLiveEdge(unittest.IsolatedAsyncioTestCase):

    async def test_seek_to_live_ceiling_lands_exactly_on_ceiling_not_ten_seconds_early(self):
        from app.processing.clock import PlaybackClock

        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        engine = _make_engine(live=True, max_offset_ms=200_000)
        engine._clock = PlaybackClock(start)
        engine._duration = 3600.0
        ceiling_offset_s = 185.0

        await engine._seek(ceiling_offset_s)

        self.assertAlmostEqual(
            engine._clock.offset_seconds, ceiling_offset_s, places=3,
            msg=(
                f"_seek({ceiling_offset_s}) landed the clock at "
                f"{engine._clock.offset_seconds}s, expected exactly "
                f"{ceiling_offset_s}s"
            ))


class ExplicitGoLiveSeekConvergesWithFreshConnectLanding(unittest.IsolatedAsyncioTestCase):

    async def test_seek_live_lands_at_wall_clock_value_same_as_fresh_connect(self):
        from app.processing.clock import PlaybackClock

        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        elapsed_s = 63.25
        wall_ms = int(elapsed_s * 1000)
        engine = _make_engine(live=True, max_offset_ms=999_000)
        engine._start_time = start
        engine._live_ref_mono = _MONO_BASE
        engine._clock = PlaybackClock(start)
        engine._duration = 3600.0

        with _patch_wall_clock_now(start, lambda: wall_ms):
            ceiling_ms = engine._live_edge_ms()
            await engine._seek(ceiling_ms / 1000.0)

        self.assertAlmostEqual(
            engine._clock.offset_seconds, elapsed_s, places=3,
            msg=(
                f"Explicit go-live seek landed at {engine._clock.offset_seconds}s, "
                f"expected {elapsed_s}s (raw wall-clock elapsed), matching "
                f"the fresh-connect landing point "
                f"(scoping-Orts6BRn-wallclock-playhead.md AC-W7)"
            ))


class OrdinaryHistorySeekLandsExactlyOnRequestedOffset(unittest.IsolatedAsyncioTestCase):

    async def test_seek_to_offset_100_lands_at_100_not_90(self):
        from app.processing.clock import PlaybackClock

        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        engine = _make_engine(live=False, max_offset_ms=3_600_000)
        engine._clock = PlaybackClock(start)
        engine._duration = 3600.0

        await engine._seek(100.0)

        self.assertAlmostEqual(
            engine._clock.offset_seconds, 100.0, places=3,
            msg=(
                f"_seek(100.0) landed the clock at {engine._clock.offset_seconds}s, "
                f"expected exactly 100.0s"
            ))


class CompletedReplayLiveEdgeIsUnaffectedByMargin(unittest.TestCase):
    def test_completed_replay_returns_raw_data_edge_with_no_margin_applied(self):
        raw_edge_ms = 3_600_000
        engine = _make_engine(live=False, max_offset_ms=raw_edge_ms)
        engine._preprocess_done.set()

        ceiling_ms = engine._live_edge_ms()

        self.assertEqual(
            ceiling_ms, raw_edge_ms,
            "Completed-replay _live_edge_ms() should return the raw data "
            "edge unmodified -- this branch was already margin-free before "
            "card 132 and is confirmed unchanged by it")


class StillBuildingReplayLiveEdgeIsUnaffectedByWallClock(unittest.TestCase):

    def test_still_building_replay_returns_raw_edge_no_margin(self):
        raw_edge_ms = 400_000
        engine = _make_engine(live=False, max_offset_ms=raw_edge_ms)

        ceiling_ms = engine._live_edge_ms()

        expected_ms = raw_edge_ms
        self.assertEqual(
            ceiling_ms, expected_ms,
            f"_live_edge_ms() (still-building replay) returned {ceiling_ms}, "
            f"expected {expected_ms} (raw edge, no margin -- card 132) -- "
            f"self._live=False must never reach the wall-clock branch "
            f"(scoping-Orts6BRn-wallclock-playhead.md AC-W8)")

    def test_still_building_replay_never_calls_the_live_data_now(self):
        raw_edge_ms = 400_000
        engine = _make_engine(live=False, max_offset_ms=raw_edge_ms)

        def _boom():
            raise AssertionError(
                "_data_now_ms() must not be called for a "
                "still-building replay (self._live=False)")

        engine._data_now_ms = _boom
        engine._live_edge_ms()


class QuietPeriodHeartbeatCadenceDoesNotFreezeTheClock(unittest.TestCase):

    def test_zero_frozen_ticks_across_two_heartbeat_cycles(self):
        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        engine = _make_engine(live=True, max_offset_ms=0)
        engine._start_time = start
        engine._live_ref_mono = _MONO_BASE

        from app.processing.clock import PlaybackClock
        engine._clock = PlaybackClock(start)

        heartbeat_interval_s = 15.5
        step_s = 0.1
        n_cycles = 2
        total_sim_s = heartbeat_interval_s * n_cycles

        fake_mono = [1_000_000.0]
        fake_elapsed_s = [0.0]

        def fake_monotonic():
            return fake_mono[0]

        with mock.patch("time.monotonic", side_effect=fake_monotonic), \
                _patch_wall_clock_now(start, lambda: fake_elapsed_s[0] * 1000):
            first_edge_ms = int(heartbeat_interval_s * 1000)
            engine._db.set_max_offset_ms(first_edge_ms)
            initial_ceiling_ms = engine._live_edge_ms()
            self.assertIsNotNone(initial_ceiling_ms)
            engine._clock.seek_to_offset(initial_ceiling_ms / 1000.0)
            engine._clock.play()

            frozen_time_s = 0.0
            elapsed_s = 0.0
            next_heartbeat_s = heartbeat_interval_s

            while elapsed_s < total_sim_s:
                fake_mono[0] += step_s
                fake_elapsed_s[0] += step_s
                elapsed_s += step_s

                if elapsed_s >= next_heartbeat_s:
                    edge_ms = int((heartbeat_interval_s + elapsed_s) * 1000)
                    engine._db.set_max_offset_ms(edge_ms)
                    next_heartbeat_s += heartbeat_interval_s

                offset_before_ms = engine._clock.offset_seconds * 1000
                engine._clock.tick()

                ceiling_ms = engine._live_edge_ms()
                if ceiling_ms is not None and engine._clock.offset_seconds * 1000 > ceiling_ms:
                    engine._clock.seek_to_offset(ceiling_ms / 1000.0)

                offset_after_ms = engine._clock.offset_seconds * 1000
                if offset_after_ms <= offset_before_ms + 1e-6:
                    frozen_time_s += step_s

        self.assertEqual(
            frozen_time_s, 0.0,
            f"Clock was frozen at the live-edge ceiling for {frozen_time_s:.1f}s "
            f"total across {n_cycles} heartbeat cycles ({total_sim_s:.1f}s "
            f"simulated) -- expected ZERO frozen ticks under the wall-clock "
            f"redesign (data stays healthy throughout; the ceiling should "
            f"never lag the free-running clock) "
            f"(scoping-Orts6BRn-wallclock-playhead.md AC-W4)")


class _FakeWebSocket:
    """Fake web socket."""

    def __init__(self):
        self.sent: list[str] = []

    async def send_text(self, data: str) -> None:
        self.sent.append(data)


class AddClientAppliesLiveEdgeCeilingOnFirstConnect(unittest.IsolatedAsyncioTestCase):

    async def test_first_client_lands_clock_at_live_edge_ms_return_value(self):
        from app.processing.clock import PlaybackClock

        start = datetime(2026, 8, 20, 12, 0, 0, tzinfo=timezone.utc)
        elapsed_s = 51.4
        wall_ms = int(elapsed_s * 1000)
        data_ms = 999_000

        engine = _make_engine(live=True, max_offset_ms=data_ms)
        engine._start_time = start
        engine._live_ref_mono = _MONO_BASE
        engine._clock = PlaybackClock(start)
        engine._duration = 3600.0
        engine._baseline_ready.set()

        ws = _FakeWebSocket()

        with _patch_wall_clock_now(start, lambda: wall_ms):
            client_id = await engine.add_client(ws)

        self.assertEqual(client_id, 1)
        self.assertTrue(engine._initial_live_seek_done)
        self.assertAlmostEqual(
            engine._clock.offset_seconds, elapsed_s, places=3,
            msg=(
                f"add_client()'s first-connect seek landed the clock at "
                f"{engine._clock.offset_seconds}s, expected {elapsed_s}s "
                f"(raw wall-clock elapsed, matching _live_edge_ms()'s own "
                f"return value) -- session.py:554's call site diverged from "
                f"_live_edge_ms() itself"
            ))


if __name__ == "__main__":
    unittest.main()
