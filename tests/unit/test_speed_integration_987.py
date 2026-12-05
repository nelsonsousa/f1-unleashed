import ast
import math
import unittest
from pathlib import Path

import numpy as np

from app.processing import speed_integration as si

KMH_50MS = 180.0
LENGTH = 1000.0
SPREV = 500.0


def mode_name(mode):
    return str(getattr(mode, "name", mode)).upper()


def make(t, speed, i, rpm=None, gear=5, throttle=50.0, brake=0.0):
    return si.SpeedSample(t=t, speed_kmh=speed, rpm=9000.0 + 7.0 * i if rpm is None else rpm,
                          gear=gear, throttle=throttle, brake=brake)


def dense(t0, t1, speed=KMH_50MS, step=0.25, held=None, start_index=0, **kw):
    out = []
    k = 0
    while True:
        t = t0 + k * step
        if t > t1 + 1e-9:
            break
        if held is not None and held[0] - 1e-9 <= t <= held[1] + 1e-9:
            out.append(make(t, speed, 0, rpm=1234.0, gear=4, **kw))
        else:
            out.append(make(t, speed, start_index + k, **kw))
        k += 1
    return out


def offgrid(t0, t1, speed=KMH_50MS):
    out = []
    j = 0
    while True:
        t = round(t0 + 0.05 + 0.1 * j, 10)
        if t > t1 + 0.1:
            break
        out.append(make(t, speed, j))
        j += 1
    return out


def run(stations, dists, samples="fresh", s_prev=SPREV, t_prev=0.0, t=1.0, length=LENGTH):
    if isinstance(samples, str):
        samples = dense(t_prev - 0.5, t)
    return si.select(np.array(stations, dtype=float), np.array(dists, dtype=float),
                     s_prev, t_prev, t, samples, length)


class IntegrateDistance(unittest.TestCase):
    def test_constant_180_kmh_over_one_second_integrates_to_50_m(self):
        r = si.integrate(dense(0.0, 1.0), 0.0, 1.0)
        self.assertAlmostEqual(r.distance_m, 50.0, delta=0.01)
        self.assertTrue(r.fresh)
        self.assertEqual(r.reason, "")

    def test_linear_ramp_zero_to_100_kmh_over_two_seconds_integrates_to_27_78_m(self):
        samples = [make(0.25 * k, 50.0 * 0.25 * k, k) for k in range(9)]
        r = si.integrate(samples, 0.0, 2.0)
        self.assertAlmostEqual(r.distance_m, 100.0 / 3.6, delta=0.05)

    def test_edges_are_extended_as_constant_from_nearest_valid_sample(self):
        samples = [make(0.6, 36.0, 0), make(1.4, 72.0, 1)]
        r = si.integrate(samples, 0.0, 2.0)
        self.assertAlmostEqual(r.distance_m, 30.0, delta=0.01)
        self.assertTrue(r.fresh)

    def test_constant_speed_edges_extended_from_interior_samples(self):
        samples = [make(0.1 + 0.2 * k, 36.0, k) for k in range(5)]
        r = si.integrate(samples, 0.0, 1.0)
        self.assertAlmostEqual(r.distance_m, 10.0, delta=0.01)

    def test_invalid_sample_in_the_middle_does_not_change_distance(self):
        base = dense(19.5, 23.0)
        bad = list(base)
        k = [i for i, s in enumerate(bad) if abs(s.t - 21.0) < 1e-9][0]
        bad[k] = make(21.0, 400.0, k, throttle=104.0)
        r = si.integrate(bad, 20.0, 23.0)
        self.assertAlmostEqual(r.distance_m, 150.0, delta=0.01)
        self.assertTrue(r.fresh)

    def test_stationary_car_with_identical_zero_speed_samples_has_zero_distance_and_is_fresh(self):
        samples = [make(19.5 + 0.25 * k, 0.0, 0, rpm=800.0, gear=1, throttle=0.0, brake=0.0) for k in range(15)]
        r = si.integrate(samples, 20.0, 23.0)
        self.assertTrue(r.fresh, r.reason)
        self.assertAlmostEqual(r.distance_m, 0.0, delta=1e-6)


class SampleCount(unittest.TestCase):
    def test_one_sample_strictly_inside_gives_n_1(self):
        r = si.integrate([make(9.5, 100.0, 0), make(10.5, 100.0, 1)], 10.0, 11.0)
        self.assertEqual(r.n, 1)

    def test_six_samples_inside_give_n_6(self):
        samples = [make(9.5, 100.0, 0)] + [make(10.3 + 0.3 * k, 100.0, k + 1) for k in range(6)]
        r = si.integrate(samples, 10.0, 12.0)
        self.assertEqual(r.n, 6)
        self.assertTrue(r.fresh, r.reason)

    def test_zero_samples_inside_give_n_1(self):
        r = si.integrate([make(9.9, 100.0, 0), make(10.7, 100.0, 1)], 10.0, 10.6)
        self.assertEqual(r.n, 1)
        self.assertTrue(r.fresh, r.reason)

    def test_sample_at_ta_is_excluded_and_sample_at_tb_is_included(self):
        r = si.integrate([make(10.0, 100.0, 0), make(10.5, 100.0, 1), make(11.0, 100.0, 2)], 10.0, 11.0)
        self.assertEqual(r.n, 2)

    def test_invalid_samples_are_not_counted(self):
        samples = dense(19.5, 23.0)
        self.assertEqual(si.integrate(samples, 20.0, 23.0).n, 12)
        k = [i for i, s in enumerate(samples) if abs(s.t - 21.0) < 1e-9][0]
        for repl in (make(21.0, 180.0, k, throttle=104.0), make(21.0, 180.0, k, brake=101.0),
                     make(21.0, 432.1, k), make(21.0, -1.0, k), make(21.0, float("nan"), k),
                     make(21.0, float("inf"), k), make(21.0, None, k)):
            s2 = list(samples)
            s2[k] = repl
            self.assertEqual(si.integrate(s2, 20.0, 23.0).n, 11, repl)

    def test_boundary_valid_values_are_counted(self):
        samples = dense(19.5, 23.0)
        k = [i for i, s in enumerate(samples) if abs(s.t - 21.0) < 1e-9][0]
        for repl in (make(21.0, 180.0, k, throttle=100.0), make(21.0, 180.0, k, brake=100.0),
                     make(21.0, 432.0, k), make(21.0, 0.0, k), make(21.0, 180.0, k, throttle=None, brake=None)):
            s2 = list(samples)
            s2[k] = repl
            self.assertEqual(si.integrate(s2, 20.0, 23.0).n, 12, repl)


class Staleness(unittest.TestCase):
    TA, TB = 20.0, 23.0

    def integ(self, samples, ta=None, tb=None):
        return si.integrate(samples, self.TA if ta is None else ta, self.TB if tb is None else tb)

    def test_dense_telemetry_is_fresh_with_empty_reason(self):
        r = self.integ(dense(19.5, 23.0))
        self.assertTrue(r.fresh)
        self.assertEqual(r.reason, "")

    def stale_cases(self):
        return {
            "no_sample_near_ta": dense(21.5, 23.0),
            "no_sample_near_tb": dense(19.5, 20.9),
            "gap_1_5_s": dense(19.5, 21.0) + dense(22.5, 23.0, start_index=40),
            "held_run": dense(19.5, 23.0, held=(20.5, 21.5)),
        }

    def test_each_staleness_criterion_alone_makes_telemetry_not_fresh(self):
        for name, samples in self.stale_cases().items():
            with self.subTest(name):
                r = self.integ(samples)
                self.assertFalse(r.fresh)
                self.assertTrue(r.reason)

    def test_each_staleness_criterion_has_a_distinct_reason(self):
        reasons = {name: self.integ(s).reason for name, s in self.stale_cases().items()}
        reasons["cap"] = si.integrate(dense(19.5, 40.5), 20.0, 40.5).reason
        self.assertEqual(len(set(reasons.values())), len(reasons), reasons)

    def test_held_run_of_075_s_is_not_stale(self):
        r = self.integ(dense(19.5, 23.0, held=(20.5, 21.25)))
        self.assertTrue(r.fresh, r.reason)

    def test_held_run_entirely_before_the_interval_is_not_stale(self):
        r = self.integ(dense(17.5, 23.0, held=(17.5, 18.75)))
        self.assertTrue(r.fresh, r.reason)

    def test_held_run_of_one_second_overlapping_the_interval_start_is_stale(self):
        r = self.integ(dense(18.5, 23.0, held=(18.5, 20.5)))
        self.assertFalse(r.fresh)

    def test_throttle_104_samples_discarded_leave_a_gap_and_are_stale(self):
        good_a = dense(19.5, 21.0)
        bad = dense(21.25, 22.25, throttle=104.0, start_index=10)
        good_b = dense(22.5, 23.0, start_index=20)
        r = self.integ(good_a + bad + good_b)
        self.assertFalse(r.fresh)
        self.assertEqual(r.reason, self.integ(self.stale_cases()["gap_1_5_s"]).reason)

    def test_brake_over_100_samples_are_discarded_the_same_way(self):
        good_a = dense(19.5, 21.0)
        bad = dense(21.25, 22.25, brake=104.0, start_index=10)
        good_b = dense(22.5, 23.0, start_index=20)
        self.assertFalse(self.integ(good_a + bad + good_b).fresh)

    def test_all_non_finite_speeds_are_not_fresh(self):
        for v in (float("nan"), float("inf"), None):
            with self.subTest(v=v):
                self.assertFalse(self.integ(dense(19.5, 23.0, speed=v)).fresh)

    def test_empty_samples_are_not_fresh_and_n_is_1(self):
        r = self.integ([])
        self.assertFalse(r.fresh)
        self.assertTrue(r.reason)
        self.assertEqual(r.n, 1)

    def test_single_non_finite_sample_among_dense_telemetry_is_discarded_and_still_fresh(self):
        s = dense(19.5, 23.0)
        k = [i for i, x in enumerate(s) if abs(x.t - 21.0) < 1e-9][0]
        s[k] = make(21.0, float("nan"), k)
        r = self.integ(s)
        self.assertTrue(r.fresh, r.reason)
        self.assertAlmostEqual(r.distance_m, 150.0, delta=0.01)

    def test_interval_of_20_s_is_fresh(self):
        r = si.integrate(dense(19.5, 40.0), 20.0, 40.0)
        self.assertTrue(r.fresh, r.reason)
        self.assertAlmostEqual(r.distance_m, 1000.0, delta=0.05)

    def test_interval_of_10_5_s_is_fresh_after_the_cap_was_raised(self):
        r = si.integrate(dense(19.5, 30.5), 20.0, 30.5)
        self.assertTrue(r.fresh, r.reason)

    def test_interval_of_20_5_s_is_not_fresh(self):
        r = si.integrate(dense(19.5, 40.5), 20.0, 40.5)
        self.assertFalse(r.fresh)
        self.assertTrue(r.reason)

    def test_zero_and_negative_intervals_are_not_fresh(self):
        s = dense(19.5, 23.0)
        self.assertFalse(si.integrate(s, 21.0, 21.0).fresh)
        self.assertFalse(si.integrate(s, 22.0, 21.0).fresh)


class RegionFormula(unittest.TestCase):
    def reg(self, d, n):
        return si.region_for(si.Integration(distance_m=d, n=n, fresh=True, reason=""))

    def test_relative_half_width_is_0_5_over_sqrt_n_clamped_to_010_050(self):
        for n, w in ((1, 0.5), (4, 0.25), (25, 0.10), (400, 0.10)):
            with self.subTest(n=n):
                self.assertAlmostEqual(self.reg(1000.0, n).w, w, places=9)

    def test_intermediate_n_follows_the_sqrt_law(self):
        self.assertAlmostEqual(self.reg(1000.0, 2).w, 0.5 / math.sqrt(2), places=9)
        self.assertAlmostEqual(self.reg(1000.0, 9).w, 0.5 / 3.0, places=9)

    def test_d_200_n_1_gives_100_to_300(self):
        r = self.reg(200.0, 1)
        self.assertAlmostEqual(r.half_width_m, 100.0, places=9)
        self.assertAlmostEqual(r.lo_m, 100.0, places=9)
        self.assertAlmostEqual(r.hi_m, 300.0, places=9)

    def test_d_20_n_1_is_floored_to_30_m_and_back_allowance_10_m(self):
        r = self.reg(20.0, 1)
        self.assertAlmostEqual(r.half_width_m, 30.0, places=9)
        self.assertAlmostEqual(r.lo_m, -10.0, places=9)
        self.assertAlmostEqual(r.hi_m, 50.0, places=9)

    def test_d_0_gives_minus_10_to_30(self):
        r = self.reg(0.0, 1)
        self.assertAlmostEqual(r.lo_m, -10.0, places=9)
        self.assertAlmostEqual(r.hi_m, 30.0, places=9)

    def test_d_60_n_1_gives_30_to_90(self):
        r = self.reg(60.0, 1)
        self.assertAlmostEqual(r.lo_m, 30.0, places=9)
        self.assertAlmostEqual(r.hi_m, 90.0, places=9)

    def test_large_d_with_large_n_uses_ten_percent(self):
        r = self.reg(1000.0, 400)
        self.assertAlmostEqual(r.half_width_m, 100.0, places=9)
        self.assertAlmostEqual(r.lo_m, 900.0, places=9)
        self.assertAlmostEqual(r.hi_m, 1100.0, places=9)

    def test_lower_bound_never_goes_below_minus_10_m(self):
        for d in (0.0, 5.0, 15.0, 39.0):
            self.assertGreaterEqual(self.reg(d, 1).lo_m, -10.0 - 1e-9)

    def test_region_for_is_pure(self):
        a = self.reg(123.0, 3)
        b = self.reg(123.0, 3)
        self.assertEqual(tuple(a), tuple(b))


class BandEdges(unittest.TestCase):
    def setUp(self):
        self.region = si.region_for(si.Integration(distance_m=60.0, n=1, fresh=True, reason=""))

    def test_station_exactly_at_lo_and_hi_are_in_region(self):
        m = si.in_region(np.array([530.0, 590.0]), SPREV, self.region, LENGTH)
        self.assertEqual(m.dtype, bool)
        self.assertTrue(m.all())

    def test_station_0_1_m_outside_either_edge_is_not_in_region(self):
        m = si.in_region(np.array([529.9, 590.1]), SPREV, self.region, LENGTH)
        self.assertFalse(m.any())

    def test_mask_has_one_entry_per_station_and_marks_each_independently(self):
        m = si.in_region(np.array([100.0, 560.0, 900.0, 530.0]), SPREV, self.region, LENGTH)
        self.assertEqual(m.tolist(), [False, True, False, True])

    def test_wrapped_distance_across_the_seam(self):
        m = si.in_region(np.array([10.0, 70.0, 9.9, 70.1]), 980.0, self.region, LENGTH)
        self.assertEqual(m.tolist(), [True, True, False, False])

    def test_negative_wrapped_distance_at_minus_10_is_in_and_beyond_is_out(self):
        region = si.region_for(si.Integration(distance_m=0.0, n=1, fresh=True, reason=""))
        m = si.in_region(np.array([995.0, 994.9]), 5.0, region, LENGTH)
        self.assertEqual(m.tolist(), [True, False])

    def test_empty_input_gives_empty_mask(self):
        self.assertEqual(len(si.in_region(np.array([]), SPREV, self.region, LENGTH)), 0)


class WindowA(unittest.TestCase):
    def test_minus_50_and_plus_200_are_eligible(self):
        m = si.in_window_a(np.array([450.0, 700.0]), SPREV, LENGTH)
        self.assertEqual(m.dtype, bool)
        self.assertTrue(m.all())

    def test_minus_50_1_and_plus_200_1_are_not_eligible(self):
        m = si.in_window_a(np.array([449.9, 700.1]), SPREV, LENGTH)
        self.assertFalse(m.any())

    def test_window_wraps_across_the_seam(self):
        m = si.in_window_a(np.array([950.0, 200.0, 949.9, 200.1]), 0.0, LENGTH)
        self.assertEqual(m.tolist(), [True, True, False, False])
        m = si.in_window_a(np.array([929.9, 930.0, 180.0, 180.1]), 980.0, LENGTH)
        self.assertEqual(m.tolist(), [False, True, True, False])

    def test_station_at_prev_is_eligible(self):
        self.assertTrue(si.in_window_a(np.array([SPREV]), SPREV, LENGTH)[0])


class SelectModes(unittest.TestCase):
    def test_nearest_inside_region_is_returned_as_nearest_in_region(self):
        sel = run([560.0, 900.0], [3.0, 5.0])
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "NEAREST_IN_REGION")
        self.assertTrue(sel.integration.fresh)
        self.assertAlmostEqual(sel.integration.distance_m, 50.0, delta=0.01)

    def test_fold_global_nearest_outside_region_selects_integrated_candidate(self):
        sel = run([700.0, 550.0], [1.0, 4.0])
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "INTEGRATED")

    def test_fold_nearest_behind_the_car_is_excluded(self):
        sel = run([400.0, 550.0], [1.0, 4.0])
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "INTEGRATED")

    def test_inside_region_pick_is_nearest_by_distance_not_nearest_to_prediction(self):
        sel = run([552.0, 578.0, 900.0], [5.0, 2.0, 1.0])
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "INTEGRATED")

    def test_fresh_but_nothing_in_region_falls_back_to_window_a(self):
        sel = run([900.0, 650.0, 300.0], [1.0, 3.0, 2.0])
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_fresh_nothing_in_region_and_nothing_in_window_a_gives_nearest_fallback(self):
        sel = run([900.0, 300.0], [1.0, 2.0])
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")

    def test_fresh_nothing_in_region_with_previous_fix_older_than_1_s_gives_nearest_fallback(self):
        sel = run([900.0, 650.0], [1.0, 3.0], t=1.5)
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")

    def test_selection_exposes_integration_region_and_reason(self):
        sel = run([560.0, 900.0], [3.0, 5.0])
        self.assertTrue(hasattr(sel, "region"))
        self.assertTrue(hasattr(sel, "reason"))
        self.assertAlmostEqual(sel.region.lo_m, 20.0, delta=0.01)
        self.assertAlmostEqual(sel.region.hi_m, 80.0, delta=0.01)


class SelectStaleTelemetry(unittest.TestCase):
    STATIONS = [900.0, 530.0]
    DISTS = [1.0, 3.0]

    def stale_inputs(self):
        return {
            "no_sample_near_ta": dense(1.2, 1.8),
            "held_run": dense(-0.5, 1.2, held=(-0.5, 0.5)),
            "throttle_104": dense(-0.5, 1.5, throttle=104.0),
            "nan_speed": dense(-0.5, 1.5, speed=float("nan")),
            "empty": [],
        }

    def test_each_stale_input_gives_window_a_with_not_fresh_integration(self):
        for name, samples in self.stale_inputs().items():
            with self.subTest(name):
                sel = run(self.STATIONS, self.DISTS, samples=samples, t=0.9)
                self.assertEqual(mode_name(sel.mode), "WINDOW_A")
                self.assertEqual(sel.index, 1)
                self.assertFalse(sel.integration.fresh)
                self.assertTrue(sel.integration.reason)

    def test_stale_telemetry_uses_window_a_even_when_nearest_is_already_inside(self):
        sel = run([520.0, 640.0], [1.0, 2.0], samples=[], t=0.5)
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_window_a_minus_50_edge_candidate_is_eligible(self):
        sel = run([450.0, 900.0], [5.0, 1.0], samples=[], t=0.5)
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_window_a_plus_200_edge_candidate_is_eligible(self):
        sel = run([700.0, 900.0], [5.0, 1.0], samples=[], t=0.5)
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_candidates_just_outside_window_a_are_not_eligible(self):
        for st in (449.9, 700.1):
            with self.subTest(st=st):
                sel = run([st, 900.0], [5.0, 1.0], samples=[], t=0.5)
                self.assertEqual(sel.index, 1)
                self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")

    def test_window_a_picks_nearest_by_distance_among_eligible(self):
        sel = run([520.0, 640.0, 900.0], [4.0, 2.0, 1.0], samples=[], t=0.5)
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_no_eligible_candidate_gives_nearest_fallback(self):
        sel = run([300.0, 900.0], [5.0, 1.0], samples=[], t=0.5)
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")

    def test_previous_fix_exactly_1_s_old_still_applies_window_a(self):
        sel = run([530.0, 900.0], [5.0, 1.0], samples=[], t=1.0)
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_previous_fix_1_1_s_old_gives_global_nearest(self):
        sel = run([530.0, 900.0], [5.0, 1.0], samples=[], t=1.1)
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")


class SelectLongIntervals(unittest.TestCase):
    L = 20000.0
    S = 10000.0

    def test_five_second_interval_integrates_and_selects_integrated(self):
        sel = run([10100.0, 10260.0], [1.0, 3.0], s_prev=self.S, t_prev=0.0, t=5.0, length=self.L)
        self.assertAlmostEqual(sel.integration.distance_m, 250.0, delta=0.05)
        self.assertEqual(sel.integration.n, 20)
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "INTEGRATED")

    def test_twenty_second_interval_is_still_used(self):
        sel = run([10500.0, 11000.0], [1.0, 3.0], s_prev=self.S, t_prev=0.0, t=20.0, length=self.L)
        self.assertTrue(sel.integration.fresh)
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "INTEGRATED")

    def test_interval_over_20_s_is_not_fresh_and_gives_global_nearest(self):
        sel = run([10500.0, 11000.0], [1.0, 3.0], s_prev=self.S, t_prev=0.0, t=20.5, length=self.L)
        self.assertFalse(sel.integration.fresh)
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")


class SelectFallbacks(unittest.TestCase):
    def test_no_previous_fix_is_plain_nearest(self):
        sel = si.select(np.array([700.0, 550.0]), np.array([4.0, 1.0]), None, None, 1.0, dense(0.0, 1.0), LENGTH)
        self.assertEqual(sel.index, 1)
        self.assertEqual(mode_name(sel.mode), "NEAREST")

    def test_single_candidate_is_plain_nearest_even_outside_region(self):
        sel = run([900.0], [2.0])
        self.assertEqual(sel.index, 0)
        self.assertEqual(mode_name(sel.mode), "NEAREST")

    def test_zero_candidates_give_no_index(self):
        sel = run([], [])
        self.assertIsNone(sel.index)
        self.assertEqual(mode_name(sel.mode), "NEAREST")


class SelectResetSemantics(unittest.TestCase):
    def setUp(self):
        self.samples = offgrid(-0.05, 2.0)

    def sel(self, t_prev, t):
        return run([560.0, 900.0], [3.0, 5.0], samples=self.samples, t_prev=t_prev, t=t)

    def test_rejected_fix_keeps_t_prev_and_next_call_integrates_longer_with_larger_n(self):
        first = self.sel(0.0, 1.0)
        after_reject = self.sel(0.0, 2.0)
        self.assertEqual(first.integration.n, 10)
        self.assertEqual(after_reject.integration.n, 20)
        self.assertAlmostEqual(first.integration.distance_m, 50.0, delta=0.01)
        self.assertAlmostEqual(after_reject.integration.distance_m, 100.0, delta=0.01)

    def test_accepted_fix_restarts_integration_from_its_time(self):
        after_accept = self.sel(1.0, 2.0)
        self.assertEqual(after_accept.integration.n, 10)
        self.assertAlmostEqual(after_accept.integration.distance_m, 50.0, delta=0.01)


class NoChangeWhereConsistent(unittest.TestCase):
    def test_1000_random_non_fold_fixes_equal_plain_nearest(self):
        rng = np.random.default_rng(987)
        length = 5000.0
        for trial in range(1000):
            v_ms = rng.uniform(40.0, 300.0) / 3.6
            k = int(rng.integers(3, 11))
            ta = float(rng.uniform(0.0, 100.0))
            tb = ta + k * 0.1
            samples = [make(ta + 0.05 + 0.1 * j, v_ms * 3.6, j + 1) for j in range(-1, k + 1)]
            d = v_ms * (k * 0.1)
            w = min(0.5, max(0.1, 0.5 / math.sqrt(k)))
            h = max(30.0, w * d)
            lo, hi = max(-10.0, d - h), d + h
            s_prev = float(rng.uniform(0.0, length))
            m = int(rng.integers(2, 5))
            stations = rng.uniform(0.0, length, m)
            dists = rng.uniform(3.5, 20.0, m)
            pos = int(rng.integers(0, m))
            stations[pos] = (s_prev + rng.uniform(lo + 1.0, hi - 1.0)) % length
            dists[pos] = rng.uniform(0.5, 3.0)
            sel = si.select(stations, dists, s_prev, ta, tb, samples, length)
            self.assertEqual(sel.index, pos, trial)
            self.assertEqual(sel.index, int(np.argmin(dists)), trial)
            self.assertEqual(mode_name(sel.mode), "NEAREST_IN_REGION", trial)


class Purity(unittest.TestCase):
    def tree(self):
        return ast.parse(Path(si.__file__).read_text())

    def test_module_imports_no_app_module(self):
        for node in ast.walk(self.tree()):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.assertFalse(a.name.split(".")[0] == "app", a.name)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0)
                self.assertFalse((node.module or "").split(".")[0] == "app", node.module)

    def test_module_has_no_module_level_mutable_state(self):
        for node in self.tree().body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                value = node.value
                self.assertNotIsInstance(value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp))

    def test_named_tuning_constants_exist(self):
        for name in ("W_MIN_M", "W_MAX", "W_MIN_REL", "BACK_M", "MAX_GAP_S", "TEL_JOIN_S", "END_JOIN_S", "HELD_RUN_S",
                     "WINDOW_BACK_M", "WINDOW_FWD_M", "WINDOW_FRESH_S"):
            self.assertTrue(hasattr(si, name), name)

    def test_tuning_constants_carry_the_specified_values(self):
        self.assertEqual(si.W_MIN_M, 30.0)
        self.assertEqual(si.W_MAX, 0.5)
        self.assertEqual(si.W_MIN_REL, 0.10)
        self.assertEqual(si.BACK_M, 10.0)
        self.assertEqual(si.MAX_GAP_S, 1.0)
        self.assertEqual(si.TEL_JOIN_S, 1.0)
        self.assertEqual(si.END_JOIN_S, 2.0)
        self.assertEqual(si.HELD_RUN_S, 1.0)
        self.assertEqual(si.WINDOW_BACK_M, 50.0)
        self.assertEqual(si.WINDOW_FWD_M, 200.0)
        self.assertEqual(si.WINDOW_FRESH_S, 1.0)

    def test_speed_sample_fields(self):
        self.assertEqual(si.SpeedSample._fields, ("t", "speed_kmh", "rpm", "gear", "throttle", "brake"))
        self.assertEqual(si.Integration._fields, ("distance_m", "n", "fresh", "reason"))
        self.assertEqual(si.Region._fields, ("lo_m", "hi_m", "half_width_m", "w"))
        self.assertEqual(si.Selection._fields, ("index", "mode", "integration", "region", "reason"))


if __name__ == "__main__":
    unittest.main()
