"""Projection locate."""
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.processing import projection_kernel
from app.processing.normal_projection import NormalProjector

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "projection_baku_calls.npz"

try:
    import cffi
    import ziglang
    TOOLCHAIN = True
except ImportError:
    TOOLCHAIN = False


def stadium(length_m=1000.0, width_m=30.0, step=1.0):
    """Stadium."""
    r = width_m / 2.0
    pts = [(x, 0.0) for x in np.arange(0.0, length_m, step)]
    arc = np.arange(0.0, math.pi, step / r)
    pts += [(length_m + r * math.sin(a), r - r * math.cos(a)) for a in arc]
    pts += [(x, width_m) for x in np.arange(length_m, 0.0, -step)]
    pts += [(-r * math.sin(a), r + r * math.cos(a)) for a in arc]
    return np.array(pts)


def make(mode, pts):
    with mock.patch.dict(os.environ, {"APP_PROJECTION": mode}):
        return NormalProjector(pts)


class LocateRules:
    mode = "numpy"
    width = 30.0

    @classmethod
    def build(cls, width):
        return make(cls.mode, stadium(width_m=width))

    def setUp(self):
        self.tight = self.build(30.0)
        self.wide = self.build(120.0)
        self.length = self.tight.length
        self.s_a = 500.0
        self.s_b = 1000.0 + math.pi * 15.0 + 500.0

    def test_backend_is_the_one_under_test(self):
        self.assertEqual(self.tight._fast is not None, self.mode == "c")

    def test_one_piece_in_the_circle_is_accepted_whatever_the_previous_position(self):
        for prev, dt in ((None, None), (1500.0, 0.25), (1500.0, 5.0), (0.0, 0.01), (123.0, 59.0)):
            r = self.wide.project_local((500.0, -5.0), prev, dt)
            self.assertTrue(r.converged)
            self.assertAlmostEqual(r.station, 500.0, places=6)
            self.assertEqual(r.n_roots, 1)

    def test_two_pieces_the_one_implying_an_impossible_speed_is_eliminated(self):
        r = self.tight.project_local((500.0, 12.0), self.s_a - 5.0, 0.25)
        self.assertAlmostEqual(r.station, self.s_a, places=6)
        self.assertEqual(r.n_roots, 2)
        r = self.tight.project_local((500.0, 12.0), self.s_b - 5.0, 0.25)
        self.assertAlmostEqual(r.station, self.s_b, delta=0.05)

    def test_all_pieces_too_fast_keeps_them_all_and_the_first_along_the_track_wins(self):
        r = self.tight.project_local((500.0, 12.0), self.s_a + 100.0, 0.25)
        self.assertAlmostEqual(r.station, self.s_b, delta=0.05)

    def test_a_piece_up_to_fifty_metres_behind_the_previous_position_is_acceptable(self):
        r = self.tight.project_local((500.0, 12.0), self.s_a + 30.0, 0.25)
        self.assertAlmostEqual(r.station, self.s_a, places=6)

    def test_a_piece_sixty_metres_behind_is_nearly_a_lap_ahead_and_too_fast(self):
        r = self.tight.project_local((500.0, 12.0), self.s_a + 60.0, 0.25)
        self.assertAlmostEqual(r.station, self.s_b, delta=0.05)

    def test_too_slow_is_only_a_filter_after_an_outage_and_never_removes_the_last_piece(self):
        r = self.tight.project_local((500.0, 12.0), self.s_a - 100.0, 5.0)
        self.assertAlmostEqual(r.station, self.s_a, places=6)

    def test_no_previous_position_or_one_older_than_a_minute_takes_the_nearest(self):
        for prev, dt in ((None, None), (self.s_b, 61.0), (self.s_b, math.nan), (math.nan, 1.0), (self.s_b, 0.0)):
            r = self.tight.project_local((500.0, 10.0), prev, dt)
            self.assertAlmostEqual(r.station, self.s_a, places=6, msg=f"{prev} {dt}")
            self.assertAlmostEqual(r.distance, 10.0, places=6)
        r = self.tight.project_local((500.0, 10.0), self.s_b, 1.0)
        self.assertAlmostEqual(r.station, self.s_b, delta=0.05)

    def test_slow_and_fast_filters_pick_the_survivor_in_the_selection(self):
        proj = self.tight
        st = np.array([100.0, 400.0])
        dist = np.array([1.0, 1.0])
        self.assertEqual(proj._local_choose(st, dist, 0.0, 5.0), 1)
        self.assertEqual(proj._local_choose(np.array([100.0, 120.0]), dist, 0.0, 5.0), 0)
        self.assertEqual(proj._local_choose(np.array([100.0, 400.0]), dist, 0.0, 1.0), 0)
        self.assertEqual(proj._local_choose(np.array([100.0, 400.0]), dist, 0.0, 0.25), 0)
        self.assertEqual(proj._local_choose(np.array([1500.0, 1000.0]), dist, 0.0, 0.25), 1)

    def test_when_nothing_is_within_fifty_metres_the_circle_grows_to_a_hundred(self):
        r = self.tight.project_local((500.0, -80.0), None, None)
        self.assertTrue(r.converged)
        self.assertAlmostEqual(r.station, 500.0, places=6)
        self.assertAlmostEqual(r.distance, 80.0, places=6)

    def test_nothing_within_a_hundred_metres_gives_no_dp(self):
        r = self.tight.project_local((500.0, -150.0), 100.0, 0.25)
        self.assertFalse(r.converged)
        self.assertTrue(math.isnan(r.station))
        self.assertTrue(math.isnan(r.offset))

    def test_a_piece_beyond_fifty_metres_is_not_a_candidate_while_another_is_inside(self):
        r = self.wide.project_local((500.0, 45.0), self.s_b, 0.25)
        self.assertEqual(r.n_roots, 1)
        self.assertAlmostEqual(r.station, 500.0, places=6)
        r = self.wide.project_local((500.0, 60.0), None, None)
        self.assertEqual(r.n_roots, 2)

    def test_the_offset_is_signed_and_the_station_wraps(self):
        r = self.tight.project_local((0.0, -3.0), None, None)
        self.assertTrue(0.0 <= r.station < self.length)
        self.assertAlmostEqual(abs(r.offset), 3.0, places=3)


class LocateRulesNumpy(LocateRules, unittest.TestCase):
    mode = "numpy"


@unittest.skipUnless(TOOLCHAIN, "needs the cffi and ziglang packages to build the library")
class LocateRulesCompiled(LocateRules, unittest.TestCase):
    mode = "c"

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        lib = projection_kernel.build(Path(cls._tmp.name) / "libproj_locate.so", force=True)
        cls._env = mock.patch.dict(os.environ, {"PROJECTION_KERNEL_LIB": str(lib)})
        cls._env.start()

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        cls._tmp.cleanup()


def _same(a, b):
    fa = (a.station, a.offset, a.distance, a.u, a.index, a.n_roots, a.converged, a.point.tolist(), a.tangent.tolist())
    fb = (b.station, b.offset, b.distance, b.u, b.index, b.n_roots, b.converged, b.point.tolist(), b.tangent.tolist())
    return all(np.array_equal(np.asarray(x, dtype=float), np.asarray(y, dtype=float), equal_nan=True)
               for x, y in zip(fa, fb))


@unittest.skipUnless(TOOLCHAIN, "needs the cffi and ziglang packages to build the library")
class CompiledEqualsNumpy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        lib = projection_kernel.build(Path(cls._tmp.name) / "libproj_locate_eq.so", force=True)
        cls._env = mock.patch.dict(os.environ, {"PROJECTION_KERNEL_LIB": str(lib)})
        cls._env.start()
        z = np.load(FIXTURE)
        cls.z = {k: z[k] for k in z.files}
        cls.ref = make("numpy", cls.z["pts"])
        cls.fast = make("c", cls.z["pts"])

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        cls._tmp.cleanup()

    def test_recorded_calls_and_perturbations_give_identical_results(self):
        z = self.z
        rng = np.random.default_rng(11)
        seen_multi = seen_null = 0
        for i in range(0, len(z["xy"]), 5):
            xy = z["xy"][i]
            prev = None if math.isnan(z["prev"][i]) else float(z["prev"][i])
            dt = float(z["t"][i] - z["t_prev"][i])
            points = [xy, xy + rng.normal(scale=15.0, size=2), xy + rng.normal(scale=60.0, size=2),
                      xy + rng.normal(scale=140.0, size=2)]
            for p in points:
                for pv, d in ((prev, dt), (prev, 0.25), (prev, 4.0), (prev, 70.0), (None, None), (prev, math.nan)):
                    want = self.ref.project_local(p, pv, d)
                    got = self.fast.project_local(p, pv, d)
                    self.assertTrue(_same(want, got), f"call {i} {p} {pv} {d}")
                    seen_multi += got.n_roots > 1
                    seen_null += not got.converged
        self.assertGreater(seen_multi, 20)
        self.assertGreater(seen_null, 10)

    def test_every_vertex_neighbourhood_is_found_by_the_grid(self):
        pts = self.z["pts"]
        rng = np.random.default_rng(5)
        for i in rng.integers(0, len(pts), 400):
            p = pts[i] + rng.uniform(-45.0, 45.0, size=2)
            self.assertTrue(_same(self.ref.project_local(p, None, None), self.fast.project_local(p, None, None)), f"vertex {i}")


if __name__ == "__main__":
    unittest.main()
