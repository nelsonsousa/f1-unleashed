import unittest
from unittest import mock

import numpy as np

from app.processing import speed_integration
from app.processing.delta_model import CarModel
from app.processing.speed_integration import (
    MAX_INTERVAL_S,
    NEAREST_FALLBACK,
    WINDOW_A,
    SpeedSample,
    integrate,
    select,
)
from tests.unit.test_delta_model_car import make_track


class CountingSamples:
    def __init__(self, samples):
        self._samples = list(samples)
        self.yielded = 0
        self.indexed = 0

    def __iter__(self):
        for s in self._samples:
            self.yielded += 1
            yield s

    def __len__(self):
        return len(self._samples)

    def __getitem__(self, i):
        self.indexed += 1
        return self._samples[i]

    @property
    def touched(self):
        return self.yielded + self.indexed


def dense(n, step=0.25, start=0.0, speed=180.0):
    return [SpeedSample(start + step * k, speed, None, None, 50 + k % 7, 0) for k in range(n)]


def candidates():
    return np.array([100.0, 600.0]), np.array([1.0, 2.0])


class OverCapBehaviour(unittest.TestCase):
    def test_integrate_over_cap_is_not_fresh_with_interval_reason(self):
        samples = dense(4000, start=-1.0)
        out = integrate(samples, 0.0, MAX_INTERVAL_S + 5.0)
        self.assertFalse(out.fresh)
        self.assertEqual(out.distance_m, 0.0)
        self.assertEqual(out.reason, "interval outside (0, 20] seconds")

    def test_integrate_exactly_at_cap_is_still_fresh(self):
        out = integrate(dense(100, start=-0.5), 0.0, MAX_INTERVAL_S)
        self.assertTrue(out.fresh)
        self.assertAlmostEqual(out.distance_m, 50.0 * MAX_INTERVAL_S, delta=0.5)

    def test_select_over_cap_with_thousands_of_samples_falls_back_to_window_a(self):
        stations, distances = candidates()
        samples = dense(4000, start=-1.0)
        sel = select(stations, distances, 90.0, 0.0, 0.5 + MAX_INTERVAL_S, samples, 1000.0)
        self.assertEqual(sel.mode, NEAREST_FALLBACK)
        self.assertEqual(sel.index, 0)
        self.assertFalse(sel.integration.fresh)
        self.assertEqual(sel.reason, "interval outside (0, 20] seconds")
        self.assertIsNone(sel.region)

    def test_select_over_cap_with_recent_previous_fix_cannot_happen_so_window_is_not_used(self):
        stations, distances = candidates()
        sel = select(stations, distances, 90.0, 0.0, 25.0, dense(50), 1000.0)
        self.assertNotEqual(sel.mode, WINDOW_A)

    def test_select_over_cap_picks_global_nearest_when_it_is_the_far_candidate(self):
        stations, distances = np.array([100.0, 600.0]), np.array([5.0, 1.0])
        sel = select(stations, distances, 90.0, 0.0, 60.0, dense(4000, start=-1.0), 1000.0)
        self.assertEqual((sel.index, sel.mode), (1, NEAREST_FALLBACK))


class OverCapCost(unittest.TestCase):
    def test_integrate_does_not_iterate_samples_when_span_exceeds_cap(self):
        counting = CountingSamples(dense(4000, start=-1.0))
        out = integrate(counting, 0.0, 700.0)
        self.assertFalse(out.fresh)
        self.assertEqual(counting.touched, 0)

    def test_integrate_does_not_validate_samples_when_span_exceeds_cap(self):
        samples = dense(4000, start=-1.0)
        with mock.patch.object(speed_integration, "_valid", wraps=speed_integration._valid) as v:
            integrate(samples, 0.0, MAX_INTERVAL_S + 0.01)
        self.assertEqual(v.call_count, 0)

    def test_integrate_does_not_sort_or_stale_check_when_span_exceeds_cap(self):
        samples = dense(4000, start=-1.0)
        with mock.patch.object(speed_integration, "_staleness", wraps=speed_integration._staleness) as st, \
                mock.patch.object(speed_integration, "_distance", wraps=speed_integration._distance) as di:
            integrate(samples, 0.0, 700.0)
        self.assertEqual(st.call_count, 0)
        self.assertEqual(di.call_count, 0)

    def test_select_does_not_iterate_samples_when_span_exceeds_cap(self):
        stations, distances = candidates()
        counting = CountingSamples(dense(4000, start=-1.0))
        sel = select(stations, distances, 90.0, 0.0, 700.0, counting, 1000.0)
        self.assertEqual(sel.mode, NEAREST_FALLBACK)
        self.assertEqual(counting.touched, 0)

    def test_control_inside_cap_does_iterate_samples(self):
        counting = CountingSamples(dense(20, start=-0.5))
        integrate(counting, 0.0, 2.0)
        self.assertGreater(counting.touched, 0)


class CarModelWindowCost(unittest.TestCase):
    def build(self, seconds, step=0.25):
        m = CarModel(make_track())
        m.on_status(0.0, True)
        for k in range(int(seconds / step)):
            m.on_cardata(step * k, 180.0, 50, 0)
        return m

    def test_window_is_empty_when_interval_exceeds_cap(self):
        m = self.build(200.0)
        self.assertGreater(len(m._sp), 500)
        self.assertEqual(m._window_samples(10.0, 10.0 + MAX_INTERVAL_S + 0.5), [])

    def test_window_is_empty_for_very_long_interval_over_whole_buffer(self):
        m = self.build(200.0)
        self.assertEqual(m._window_samples(0.0, 199.0), [])

    def test_window_within_cap_still_returns_the_slice(self):
        m = self.build(200.0)
        got = m._window_samples(10.0, 12.0)
        self.assertEqual([s.t for s in got][0], 9.0)
        self.assertEqual([s.t for s in got][-1], 13.0)

    def test_window_exactly_at_cap_is_not_emptied(self):
        m = self.build(200.0)
        self.assertGreater(len(m._window_samples(10.0, 10.0 + MAX_INTERVAL_S)), 0)


if __name__ == "__main__":
    unittest.main()
