import math
import unittest

import numpy as np

from app.processing.nearest_projection import NearestProjector

STEP = 10.0


def square(side=400.0):
    n = int(side / STEP)
    t = np.arange(n) * STEP
    z = np.zeros(n)
    s = np.full(n, side)
    return np.vstack([np.column_stack([t, z]), np.column_stack([s, t]),
                      np.column_stack([side - t, s]), np.column_stack([z, side - t])])


def hairpin(gap=40.0):
    out = [(x, 0.0) for x in range(0, 1001, 10)]
    back = [(x, gap) for x in range(1000, -1, -10)]
    return np.array(out + back)


class Basics(unittest.TestCase):
    def test_point_on_a_centreline_point_gives_its_station_and_zero_offset(self):
        fix = NearestProjector(square()).locate((200.0, 0.0))
        self.assertAlmostEqual(fix.station, 200.0)
        self.assertAlmostEqual(fix.offset, 0.0)

    def test_the_nearest_centreline_point_is_returned_without_interpolation(self):
        fix = NearestProjector(square()).locate((203.0, 4.0))
        self.assertAlmostEqual(fix.station, 200.0)
        self.assertAlmostEqual(fix.distance, math.hypot(3.0, 4.0))

    def test_station_wraps_over_the_closing_segment(self):
        fix = NearestProjector(square()).locate((0.0, 100.0))
        self.assertAlmostEqual(fix.station, 1500.0)

    def test_offset_is_signed_by_side(self):
        p = NearestProjector(square())
        self.assertAlmostEqual(p.locate((200.0, 5.0)).offset, 5.0)
        self.assertAlmostEqual(p.locate((200.0, -5.0)).offset, -5.0)

    def test_length_is_the_perimeter(self):
        self.assertAlmostEqual(NearestProjector(square()).length, 1600.0)

    def test_point_beyond_100_m_returns_none(self):
        self.assertIsNone(NearestProjector(square()).locate((200.0, -150.0)))

    def test_point_beyond_50_m_but_within_100_m_is_found(self):
        fix = NearestProjector(square()).locate((200.0, -80.0))
        self.assertAlmostEqual(fix.station, 200.0)

    def test_too_few_points_and_duplicates_are_refused(self):
        with self.assertRaises(ValueError):
            NearestProjector(np.array([[0.0, 0.0], [1.0, 0.0]]))
        with self.assertRaises(ValueError):
            NearestProjector(np.array([[0.0, 0.0], [0.0, 0.0], [1.0, 1.0]]))


class OnePerStretch(unittest.TestCase):
    def test_a_stretch_inside_the_circle_gives_one_candidate(self):
        fix = NearestProjector(square()).locate((200.0, 3.0))
        self.assertEqual(fix.n_candidates, 1)

    def test_a_stretch_running_over_the_start_of_the_list_is_one_candidate(self):
        p = NearestProjector(square())
        fix = p.locate((-5.0, -5.0))
        self.assertEqual(fix.n_candidates, 1)
        self.assertAlmostEqual(fix.station, 0.0)

    def test_two_legs_inside_the_circle_give_two_candidates(self):
        self.assertEqual(NearestProjector(hairpin()).locate((500.0, 20.0)).n_candidates, 2)


class SeveralPieces(unittest.TestCase):
    def setUp(self):
        self.p = NearestProjector(hairpin())
        self.xy = (500.0, 30.0)
        self.back_leg = 1000.0 + 40.0 + 500.0

    def test_without_history_the_nearest_piece_is_chosen(self):
        fix = self.p.locate(self.xy)
        self.assertAlmostEqual(fix.distance, 10.0)
        self.assertAlmostEqual(fix.station, self.back_leg)

    def test_with_history_the_piece_ahead_of_the_previous_station_wins_over_a_nearer_one(self):
        fix = self.p.locate(self.xy, prev_station=490.0, dt=1.0)
        self.assertAlmostEqual(fix.station, 500.0)
        self.assertAlmostEqual(fix.distance, 30.0)

    def test_a_piece_implying_over_400_kmh_is_eliminated(self):
        fix = self.p.locate(self.xy, prev_station=self.back_leg - 1.0 - 400.0 + 400.0 - 1.0, dt=0.1)
        self.assertAlmostEqual(fix.station, self.back_leg)

    def test_after_an_outage_a_piece_implying_under_100_kmh_is_eliminated(self):
        fix = self.p.locate(self.xy, prev_station=495.0, dt=10.0)
        self.assertAlmostEqual(fix.station, self.back_leg)

    def test_history_older_than_60_s_is_ignored(self):
        fix = self.p.locate(self.xy, prev_station=490.0, dt=61.0)
        self.assertAlmostEqual(fix.distance, 10.0)

    def test_nothing_in_50_m_falls_back_to_100_m(self):
        fix = self.p.locate((500.0, -70.0))
        self.assertAlmostEqual(fix.station, 500.0)

    def test_a_piece_beyond_50_m_is_not_a_candidate_when_one_exists_within(self):
        fix = NearestProjector(hairpin(gap=90.0)).locate((500.0, 20.0), prev_station=1000.0 + 90.0 + 400.0, dt=1.0)
        self.assertAlmostEqual(fix.station, 500.0)
        self.assertEqual(fix.n_candidates, 1)


class Numbers(unittest.TestCase):
    def test_circle_station_in_the_lap_and_offset_close_to_the_true_one(self):
        ang = np.arange(360) * 2 * math.pi / 360
        p = NearestProjector(np.column_stack([300 * np.cos(ang), 300 * np.sin(ang)]))
        for a in (0.1, 2.0, 5.0):
            fix = p.locate((305 * math.cos(a), 305 * math.sin(a)))
            self.assertTrue(0.0 <= fix.station < p.length)
            self.assertAlmostEqual(abs(fix.offset), 5.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
