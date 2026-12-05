import unittest
from datetime import datetime, timedelta, timezone

from app.processing.dp_reckoner import DpReckoner, MIN_CAL_N, EST_THRESHOLD_S

NUM_A = "44"
NUM_B = "1"


def _t(offset_s: float) -> datetime:
    return datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)


def _seeded(num: str = NUM_A, *, c: float = 0.01) -> DpReckoner:
    r = DpReckoner()
    r._C = c
    r._cal_n = MIN_CAL_N
    return r


class LastKnownDpBeforeAnyRealFix(unittest.TestCase):
    def test_last_known_dp_is_none_before_any_real_fix(self):
        r = DpReckoner()
        self.assertIsNone(r.last_known_dp(NUM_A))

    def test_ms_since_last_known_is_none_before_any_real_fix(self):
        r = DpReckoner()
        self.assertIsNone(r.ms_since_last_known(NUM_A, _t(100.0)))

    def test_last_known_dp_stays_none_after_advance_alone_with_no_real_fix(self):
        r = _seeded()
        r.advance(NUM_A, 300.0, _t(5.0))
        self.assertIsNone(r.last_known_dp(NUM_A))
        self.assertIsNone(r.ms_since_last_known(NUM_A, _t(5.0)))


class LastKnownDpAfterARealFix(unittest.TestCase):
    def test_last_known_dp_set_after_a_real_fix(self):
        r = DpReckoner()
        r.observe_real_position(NUM_A, 17.5, _t(0.0))
        self.assertEqual(r.last_known_dp(NUM_A), 17.5)

    def test_ms_since_last_known_is_zero_immediately_after_a_fresh_real_fix(self):
        r = DpReckoner()
        r.observe_real_position(NUM_A, 17.5, _t(10.0))
        self.assertEqual(r.ms_since_last_known(NUM_A, _t(10.0)), 0.0)

    def test_ms_since_last_known_grows_with_elapsed_message_time(self):
        r = DpReckoner()
        r.observe_real_position(NUM_A, 0.0, _t(0.0))
        self.assertAlmostEqual(r.ms_since_last_known(NUM_A, _t(0.25)), 250.0, places=6)
        self.assertAlmostEqual(r.ms_since_last_known(NUM_A, _t(1.0)), 1000.0, places=6)
        self.assertAlmostEqual(r.ms_since_last_known(NUM_A, _t(60.0)), 60_000.0, places=6)

    def test_ms_since_last_known_is_a_pure_read_callable_any_number_of_times(self):
        r = DpReckoner()
        r.observe_real_position(NUM_A, 5.0, _t(0.0))
        first = r.ms_since_last_known(NUM_A, _t(2.0))
        for _ in range(10):
            self.assertEqual(r.ms_since_last_known(NUM_A, _t(2.0)), first)
        self.assertEqual(r.last_known_dp(NUM_A), 5.0)


class AdvanceNeverTouchesRealFixAnchor(unittest.TestCase):

    def test_real_dp_stays_anchored_across_a_single_advance_call(self):
        r = _seeded()
        r.observe_real_position(NUM_A, 10.0, _t(0.0))
        r.advance(NUM_A, 300.0, _t(1.0))
        self.assertEqual(r.last_known_dp(NUM_A), 10.0)
        self.assertNotEqual(
            r.current_dp(NUM_A), r.last_known_dp(NUM_A),
            "test setup: advance() must actually have moved current_dp away "
            "from the real-fix anchor, or this test proves nothing",
        )

    def test_real_dp_stays_anchored_across_many_subsequent_advance_calls(self):
        r = _seeded()
        r.observe_real_position(NUM_A, 10.0, _t(0.0))
        for i in range(1, 21):
            r.advance(NUM_A, 300.0, _t(i))
        self.assertEqual(r.last_known_dp(NUM_A), 10.0, "20 advance() calls must not move the anchor")
        self.assertAlmostEqual(r.ms_since_last_known(NUM_A, _t(20.0)), 20_000.0, places=6)
        self.assertNotAlmostEqual(r.current_dp(NUM_A), 10.0, places=3,
                                   msg="test setup: dp must have actually drifted forward")

    def test_real_dp_and_ts_update_only_on_the_next_real_fix(self):
        r = _seeded()
        r.observe_real_position(NUM_A, 10.0, _t(0.0))
        r.advance(NUM_A, 300.0, _t(1.0))
        r.advance(NUM_A, 300.0, _t(2.0))
        self.assertEqual(r.last_known_dp(NUM_A), 10.0)

        r.observe_real_position(NUM_A, 25.0, _t(3.0))
        self.assertEqual(r.last_known_dp(NUM_A), 25.0, "a new real fix must update the anchor")
        self.assertEqual(r.ms_since_last_known(NUM_A, _t(3.0)), 0.0)

    def test_ms_since_last_known_resets_to_a_small_value_on_the_next_real_fix(self):
        r = _seeded()
        r.observe_real_position(NUM_A, 10.0, _t(0.0))
        r.advance(NUM_A, 300.0, _t(5.0))
        self.assertGreater(r.ms_since_last_known(NUM_A, _t(5.0)), 0.0)

        r.observe_real_position(NUM_A, 12.0, _t(5.1))
        self.assertAlmostEqual(r.ms_since_last_known(NUM_A, _t(5.1)), 0.0, places=6)
        self.assertAlmostEqual(r.ms_since_last_known(NUM_A, _t(5.3)), 200.0, places=6)


class MultiCarIsolation(unittest.TestCase):
    def test_real_dp_real_ts_do_not_leak_between_cars(self):
        r = DpReckoner()
        r.observe_real_position(NUM_A, 10.0, _t(0.0))
        r.observe_real_position(NUM_B, 80.0, _t(0.0))

        r.observe_real_position(NUM_A, 20.0, _t(5.0))

        self.assertEqual(r.last_known_dp(NUM_A), 20.0)
        self.assertEqual(r.last_known_dp(NUM_B), 80.0, "car B's anchor must be untouched by car A's fix")
        self.assertEqual(r.ms_since_last_known(NUM_A, _t(5.0)), 0.0)
        self.assertAlmostEqual(r.ms_since_last_known(NUM_B, _t(5.0)), 5000.0, places=6)

    def test_advance_on_one_car_does_not_affect_another_cars_anchor(self):
        r = _seeded()
        r.observe_real_position(NUM_A, 0.0, _t(0.0))
        r.observe_real_position(NUM_B, 50.0, _t(0.0))
        r.advance(NUM_A, 300.0, _t(3.0))
        self.assertEqual(r.last_known_dp(NUM_B), 50.0)
        self.assertEqual(r.ms_since_last_known(NUM_B, _t(3.0)), 3000.0)

    def test_unseeded_car_stays_none_independent_of_a_seeded_sibling(self):
        r = DpReckoner()
        r.observe_real_position(NUM_A, 0.0, _t(0.0))
        self.assertIsNone(r.last_known_dp(NUM_B))
        self.assertIsNone(r.ms_since_last_known(NUM_B, _t(1.0)))


class EstThresholdConstant(unittest.TestCase):

    def test_est_threshold_s_value_unchanged_from_wb2(self):
        self.assertEqual(EST_THRESHOLD_S, 1.0)


class DeterminismAC12(unittest.TestCase):
    def test_last_known_dp_and_ms_since_are_deterministic_across_identical_runs(self):
        def run() -> list:
            r = DpReckoner()
            out = []
            out.append(r.observe_real_position(NUM_A, 0.0, _t(0.0)))
            for i in range(1, 30):
                r.advance(NUM_A, 150.0, _t(i))
                out.append(r.last_known_dp(NUM_A))
                out.append(r.ms_since_last_known(NUM_A, _t(i)))
                if i % 7 == 0:
                    r.observe_real_position(NUM_A, (i * 2.1) % 100.0, _t(i))
                    out.append(r.last_known_dp(NUM_A))
            return out

        self.assertEqual(run(), run())

    def test_no_wall_clock_reads_in_the_new_accessors(self):
        import ast
        import inspect
        import app.processing.dp_reckoner as mod

        src = inspect.getsource(mod)
        tree = ast.parse(src)
        wall_clock_names = {"now", "utcnow", "time"}
        found = []

        class _Visitor(ast.NodeVisitor):
            def visit_Call(self, node):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else (
                    func.id if isinstance(func, ast.Name) else None
                )
                if name in wall_clock_names:
                    found.append(name)
                self.generic_visit(node)

        _Visitor().visit(tree)
        self.assertEqual(found, [], f"wall-clock call(s) found: {found}")


if __name__ == "__main__":
    unittest.main()
