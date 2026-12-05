import unittest

from app.processing import speed_integration as si
from tests.unit.test_speed_integration_987 import dense, mode_name, run

TA, TB = 20.0, 23.0
END_REASON = "no valid sample near the end of the interval"
START_REASON = "no valid sample near the start of the interval"


class EndJoin(unittest.TestCase):
    def integ(self, samples):
        return si.integrate(samples, TA, TB)

    def test_constant_is_two_seconds_and_start_join_stays_one(self):
        self.assertEqual(si.END_JOIN_S, 2.0)
        self.assertEqual(si.TEL_JOIN_S, 1.0)
        self.assertEqual(si.WINDOW_FRESH_S, 1.0)

    def test_last_sample_1_6_s_before_tb_is_fresh(self):
        r = self.integ(dense(19.5, 21.4))
        self.assertTrue(r.fresh)
        self.assertEqual(r.reason, "")

    def test_last_sample_2_1_s_before_tb_is_not_fresh_with_the_end_reason(self):
        r = self.integ(dense(19.5, 20.9))
        self.assertFalse(r.fresh)
        self.assertEqual(r.reason, END_REASON)

    def test_last_sample_exactly_2_s_before_tb_is_fresh(self):
        self.assertTrue(self.integ(dense(19.5, 21.0)).fresh)

    def test_last_sample_just_over_2_s_before_tb_is_not_fresh(self):
        r = self.integ(dense(19.5, 20.99))
        self.assertFalse(r.fresh)
        self.assertEqual(r.reason, END_REASON)

    def test_first_sample_1_1_s_after_ta_is_not_fresh_with_the_start_reason(self):
        r = self.integ(dense(21.1, 23.0))
        self.assertFalse(r.fresh)
        self.assertEqual(r.reason, START_REASON)

    def test_first_sample_exactly_1_s_after_ta_is_fresh(self):
        self.assertTrue(self.integ(dense(21.0, 23.0)).fresh)

    def test_samples_only_after_tb_within_two_seconds_make_the_end_fresh(self):
        self.assertTrue(self.integ(dense(19.5, 24.9)).fresh)

    def test_distance_with_late_last_sample_extends_the_last_value(self):
        r = self.integ(dense(19.5, 21.4))
        self.assertAlmostEqual(r.distance_m, 150.0, delta=0.5)


class SelectUsesTheEndJoin(unittest.TestCase):
    def test_late_last_sample_still_gives_integrated_selection(self):
        sel = run([900.0, 560.0], [1.0, 3.0], samples=dense(-0.5, 0.4), t_prev=0.0, t=1.5)
        self.assertTrue(sel.integration.fresh)
        self.assertEqual(mode_name(sel.mode), "INTEGRATED")
        self.assertEqual(sel.index, 1)

    def test_last_sample_over_two_seconds_before_tb_gives_not_fresh_integration(self):
        sel = run([900.0, 560.0], [1.0, 3.0], samples=dense(-0.5, -0.2), t_prev=0.0, t=2.5)
        self.assertFalse(sel.integration.fresh)
        self.assertEqual(sel.integration.reason, END_REASON)


if __name__ == "__main__":
    unittest.main()
