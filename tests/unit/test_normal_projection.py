import contextlib
import inspect
import math
import unittest
from unittest import mock

import numpy as np

from app.processing.normal_projection import NormalProjector, Projection


def circle(radius, spacing=0.5):
    n = int(round(2 * math.pi * radius / spacing))
    th = np.arange(n) * 2 * math.pi / n
    return np.column_stack([radius * np.cos(th), radius * np.sin(th)]), th


def ellipse(a, b, spacing=0.5):
    t = np.linspace(0, 2 * math.pi, 200000, endpoint=False)
    xy = np.column_stack([a * np.cos(t), b * np.sin(t)])
    seg = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    length = s[-1]
    n = int(round(length / spacing))
    targets = np.arange(n) * length / n
    idx = np.searchsorted(s, targets, side="right") - 1
    return xy[np.minimum(idx, len(xy) - 1)]


def hairpin_loop(leg=100.0, gap=8.0, spacing=0.5):
    r = gap / 2.0
    pts = []
    x = np.arange(0.0, leg, spacing)
    pts += [(xi, 0.0) for xi in x]
    ths = np.arange(-math.pi / 2, math.pi / 2, spacing / r)
    pts += [(leg + r * math.cos(t), r + r * math.sin(t)) for t in ths]
    pts += [(leg - xi, gap) for xi in x]
    ths = np.arange(math.pi / 2, 3 * math.pi / 2, spacing / r)
    pts += [(r * math.cos(t), r + r * math.sin(t)) for t in ths]
    return np.array(pts)


class CurveConstruction(unittest.TestCase):
    def test_length_matches_polyline_and_stations_are_chord_cumulative(self):
        pts, _ = circle(60.0)
        p = NormalProjector(pts)
        chords = np.hypot(*(np.roll(pts, -1, axis=0) - pts).T)
        self.assertAlmostEqual(p.length, chords.sum(), places=9)
        self.assertAlmostEqual(p.station[1], chords[0], places=12)
        self.assertEqual(len(p.station), len(pts))

    def test_curve_interpolates_vertices_and_is_continuous_at_the_seam(self):
        pts, _ = circle(60.0)
        p = NormalProjector(pts)
        for i in (0, 17, len(pts) - 1):
            np.testing.assert_allclose(p.point_at_segment(i, 0.0), pts[i], atol=1e-12)
            np.testing.assert_allclose(p.point_at_segment(i, 1.0), pts[(i + 1) % len(pts)], atol=1e-12)
        a = p.tangent_at_segment(len(pts) - 1, 1.0)
        b = p.tangent_at_segment(0, 0.0)
        np.testing.assert_allclose(a, b, atol=1e-12)

    def test_curve_deviates_from_the_true_circle_by_well_under_a_millimetre(self):
        radius = 11.3
        pts, _ = circle(radius)
        p = NormalProjector(pts)
        worst = 0.0
        for i in range(0, len(pts), 3):
            for u in (0.25, 0.5, 0.75):
                q = p.point_at_segment(i, u)
                worst = max(worst, abs(math.hypot(*q) - radius))
        self.assertLess(worst, 2e-4)

    def test_polyline_chord_deviation_for_comparison_is_larger(self):
        radius = 11.3
        pts, _ = circle(radius)
        mid = 0.5 * (pts[0] + pts[1])
        chord_dev = radius - math.hypot(*mid)
        p = NormalProjector(pts)
        curve_dev = abs(math.hypot(*p.point_at_segment(0, 0.5)) - radius)
        self.assertGreater(chord_dev, 10 * curve_dev)


class RoundTrip(unittest.TestCase):
    def assert_round_trip(self, pts, stations, offsets, tol=2e-3):
        p = NormalProjector(pts)
        worst_s = worst_e = 0.0
        for s in stations:
            i, u = p.locate(s)
            c = p.point_at_segment(i, u)
            t = p.tangent_at_segment(i, u)
            for e in offsets:
                f = c + e * np.array([-t[1], t[0]])
                r = p.project(f)
                ds = (r.station - s + p.length / 2) % p.length - p.length / 2
                worst_s = max(worst_s, abs(ds))
                worst_e = max(worst_e, abs(r.offset - e))
        self.assertLess(worst_s, tol)
        self.assertLess(worst_e, tol)

    def test_circle_round_trip_inside_and_outside_to_nine_metres(self):
        pts, _ = circle(40.0)
        rng = np.random.default_rng(1)
        p = NormalProjector(pts)
        stations = rng.uniform(0, p.length, 60)
        self.assert_round_trip(pts, stations, [-9.0, -4.5, -1.0, 0.0, 1.0, 4.5, 9.0])

    def test_ellipse_round_trip_with_varying_curvature(self):
        pts = ellipse(200.0, 80.0)
        p = NormalProjector(pts)
        rng = np.random.default_rng(2)
        stations = rng.uniform(0, p.length, 80)
        self.assert_round_trip(pts, stations, [-9.0, -3.0, 3.0, 9.0])

    def test_tight_corner_radius_eleven_metres_with_seven_metre_offset(self):
        pts, _ = circle(11.3)
        p = NormalProjector(pts)
        stations = np.linspace(0.0, p.length, 40, endpoint=False)
        self.assert_round_trip(pts, stations, [-7.0, 7.0], tol=3e-3)

    def test_newton_converges_within_six_iterations(self):
        pts = ellipse(200.0, 80.0)
        p = NormalProjector(pts)
        rng = np.random.default_rng(5)
        stations = rng.uniform(0, p.length, 50)
        with mock.patch("app.processing.normal_projection._NEWTON_MAX", 6):
            self.assert_round_trip(pts, stations, [-9.0, -3.0, 3.0, 9.0], tol=1e-6)

    def test_foot_is_perpendicular_to_the_curve(self):
        pts = ellipse(200.0, 80.0)
        p = NormalProjector(pts)
        rng = np.random.default_rng(3)
        for s in rng.uniform(0, p.length, 40):
            i, u = p.locate(s)
            c = p.point_at_segment(i, u)
            f = c + rng.uniform(-9, 9) * np.array([-1.0, 1.0]) * 0.5 + rng.uniform(-3, 3, 2)
            r = p.project(f)
            d = f - r.point
            self.assertLess(abs(float(d @ r.tangent)), 1e-6)

    def test_signed_offset_positive_is_left_of_travel(self):
        pts, _ = circle(40.0)
        p = NormalProjector(pts)
        inside = p.project(np.array([39.0, 0.0]))
        outside = p.project(np.array([41.0, 0.0]))
        self.assertGreater(inside.offset, 0.0)
        self.assertLess(outside.offset, 0.0)
        self.assertAlmostEqual(abs(inside.offset), 1.0, places=3)


class RootSelection(unittest.TestCase):
    def test_without_hint_the_nearest_foot_wins(self):
        pts = hairpin_loop()
        p = NormalProjector(pts)
        f = np.array([50.0, 2.0])
        r = p.project(f)
        self.assertAlmostEqual(r.offset, 2.0 * np.sign(r.offset), places=2)
        self.assertLess(abs(r.station - 50.0), 0.05)

    def test_root_count_is_reported(self):
        pts = hairpin_loop()
        p = NormalProjector(pts)
        self.assertGreaterEqual(p.project(np.array([50.0, 4.0])).n_roots, 2)
        pts, _ = circle(40.0)
        self.assertEqual(NormalProjector(pts).project(np.array([45.0, 3.0])).n_roots, 1)


class Seam(unittest.TestCase):
    def test_stations_on_either_side_of_the_seam_are_continuous(self):
        pts, _ = circle(40.0)
        p = NormalProjector(pts)
        before = p.project(np.array([40.0, -0.2]))
        after = p.project(np.array([40.0, 0.2]))
        self.assertGreater(before.station, p.length - 0.5)
        self.assertLess(after.station, 0.5)
        self.assertLessEqual(before.station, p.length)
        self.assertGreaterEqual(after.station, 0.0)


class Batch(unittest.TestCase):
    def test_batch_matches_single_calls(self):
        pts = ellipse(200.0, 80.0)
        p = NormalProjector(pts)
        rng = np.random.default_rng(4)
        fixes = []
        for s in rng.uniform(0, p.length, 25):
            i, u = p.locate(s)
            c = p.point_at_segment(i, u)
            fixes.append(c + rng.uniform(-6, 6, 2))
        fixes = np.array(fixes)
        out = p.project_batch(fixes)
        for k, f in enumerate(fixes):
            r = p.project(f)
            self.assertAlmostEqual(out["station"][k], r.station, places=9)
            self.assertAlmostEqual(out["offset"][k], r.offset, places=9)

class GlobalOnlyContract(unittest.TestCase):
    def setUp(self):
        pts, _ = circle(40.0)
        self.p = NormalProjector(pts)
        self.f = np.array([41.0, 0.0])

    def test_projection_fields_have_no_corridor_flag(self):
        self.assertEqual(Projection._fields, ("station", "point", "tangent", "offset", "distance",
                                              "index", "u", "n_roots", "converged"))

    def test_project_signature_has_optional_gate_arguments(self):
        params = inspect.signature(NormalProjector.project).parameters
        self.assertEqual(list(params), ["self", "xy", "prev_station", "dt"])
        self.assertIsNone(params["prev_station"].default)
        self.assertIsNone(params["dt"].default)
        for kw in ("hint_station", "window_m", "max_distance_m"):
            with self.assertRaises(TypeError):
                self.p.project(self.f, **{kw: 1.0})

    def test_project_batch_signature_has_optional_gate_arguments(self):
        params = inspect.signature(NormalProjector.project_batch).parameters
        self.assertEqual(list(params), ["self", "xys", "prev_station", "dt"])
        self.assertIsNone(params["prev_station"].default)
        self.assertIsNone(params["dt"].default)
        for kw in ("hint_stations", "window_m", "max_distance_m"):
            with self.assertRaises(TypeError):
                self.p.project_batch(np.array([self.f]), **{kw: 1.0})

    def test_batch_keys_have_no_corridor_and_one_entry_per_fix(self):
        out = self.p.project_batch(np.array([self.f, [0.0, 41.0]]))
        self.assertEqual(set(out), {"station", "offset", "distance", "n_roots", "converged", "index"})
        for v in out.values():
            self.assertEqual(len(v), 2)


def same(a, b):
    for x, y in zip(a, b):
        if isinstance(x, np.ndarray):
            if not np.array_equal(x, y):
                return False
        elif x != y:
            return False
    return True


SCRIPTED_LENGTH = 1000.0


def scripted(p, stations, dists):
    n = len(stations)
    out = (np.zeros(n), np.zeros((n, 2)), np.ones((n, 2)), np.ones((n, 2)),
           np.array(dists, dtype=float), np.array(stations, dtype=float))
    patched = mock.patch.multiple(p, length=SCRIPTED_LENGTH, _candidates=lambda f: np.arange(n), _evaluate=lambda f, idx: out)

    @contextlib.contextmanager
    def scoped():
        p._cache.clear()
        p._cache_size = 0
        try:
            with patched:
                yield
        finally:
            p._cache.clear()
            p._cache_size = 0

    return scoped()


class AlongTrackGate(unittest.TestCase):
    def setUp(self):
        self.p = NormalProjector(hairpin_loop())
        self.L = self.p.length
        self.f = np.array([50.0, 2.0])
        self.near = self.p.project(self.f)
        rivals = self.p._evaluate(self.f, self.p._candidates(self.f))
        self.st = rivals[5]
        self.far = float(self.st[np.argmax(rivals[4])])

    def fixes(self, n=200):
        rng = np.random.default_rng(11)
        pts = np.column_stack([rng.uniform(-10, 110, n), rng.uniform(-4, 12, n)])
        ell = NormalProjector(ellipse(200.0, 80.0))
        e = np.column_stack([rng.uniform(-230, 230, n), rng.uniform(-110, 110, n)])
        return [(self.p, f) for f in pts] + [(ell, f) for f in e]

    def test_inactive_gate_is_bit_identical(self):
        bad = [(None, 1.0), (10.0, None), (float("nan"), 1.0), (float("inf"), 1.0),
               (10.0, float("nan")), (10.0, float("inf")), (10.0, 0.0), (10.0, -1.0)]
        for proj, f in self.fixes():
            base = proj.project(f)
            for ps, dt in bad:
                self.assertTrue(same(proj.project(f, ps, dt), base))

    def test_gate_selects_the_root_far_from_the_nearest(self):
        self.assertGreaterEqual(len(self.st), 2)
        r = self.p.project(self.f, self.far, 1.0)
        self.assertAlmostEqual(r.station, self.far, places=9)
        self.assertGreater(r.distance, self.near.distance)
        self.assertTrue(same(self.p.project(self.f, self.near.station, 1.0), self.near))

    def test_eligible_global_winner_gives_identical_result(self):
        rng = np.random.default_rng(5)
        hit = 0
        for _ in range(300):
            f = np.array([rng.uniform(0, 100), rng.uniform(-3, 11)])
            base = self.p.project(f)
            dt = rng.uniform(0.01, 1.0)
            lim = min(100.0 * dt, 200.0)
            ps = base.station - rng.uniform(-0.1 * lim, lim)
            self.assertTrue(same(self.p.project(f, ps, dt), base))
            hit += 1
        self.assertEqual(hit, 300)

    def test_nearest_among_eligible_wins_over_nearer_ineligible(self):
        with scripted(self.p, [10.0, 50.0, 60.0], [1.0, 5.0, 3.0]):
            r = self.p.project(self.f, 45.0, 0.2)
        self.assertEqual(r.station, 60.0)
        self.assertEqual(r.distance, 3.0)

    def test_no_eligible_root_returns_the_global_result(self):
        far_prev = (self.near.station + self.L / 2.0) % self.L
        for ps in (far_prev, far_prev + 1.0):
            r = self.p.project(self.f, ps, 0.5)
            if not any(abs(((s - ps + self.L / 2) % self.L) - self.L / 2) <= 50 for s in self.st):
                self.assertTrue(same(r, self.near))
        with scripted(self.p, [10.0, 50.0], [2.0, 1.0]):
            r = self.p.project(self.f, 150.0, 1.0)
            base = self.p.project(self.f)
        self.assertTrue(same(r, base))
        self.assertEqual(r._fields, Projection._fields)

    def pick(self, d, dt, prev=100.0):
        with scripted(self.p, [prev + d, 0.0 if prev + d != 0.0 else 1.0], [5.0, 1.0]) as _:
            return self.p.project(self.f, prev, dt).distance == 5.0

    def test_window_edges_are_inclusive_and_asymmetric(self):
        self.assertTrue(self.pick(100.0, 1.0))
        self.assertTrue(self.pick(-10.0, 1.0))
        self.assertFalse(self.pick(100.0 + 1e-6, 1.0))
        self.assertFalse(self.pick(-10.0 - 1e-6, 1.0))
        self.assertTrue(self.pick(30.0, 1.0))
        self.assertFalse(self.pick(-30.0, 1.0))

    def test_limit_scales_with_dt_and_is_capped(self):
        self.assertTrue(self.pick(50.0, 0.5))
        self.assertFalse(self.pick(50.0 + 1e-6, 0.5))
        self.assertTrue(self.pick(200.0, 2.0))
        for dt in (3.0, 10.0):
            self.assertFalse(self.pick(300.0, dt))
        self.assertFalse(self.pick(-30.0, 10.0))
        self.assertTrue(self.pick(-15.0, 10.0))

    def test_seam_wrap(self):
        L = SCRIPTED_LENGTH
        with scripted(self.p, [5.0, 500.0], [5.0, 1.0]):
            self.assertEqual(self.p.project(self.f, L - 10.0, 1.0).distance, 5.0)
        with scripted(self.p, [L - 3.0, 500.0], [5.0, 1.0]):
            self.assertEqual(self.p.project(self.f, 4.0, 1.0).distance, 5.0)
            self.assertEqual(self.p.project(self.f, 4.0, 0.05).distance, 1.0)
        with scripted(self.p, [5.0, 500.0], [5.0, 1.0]):
            for ps in (-10.0, L - 10.0 + 0.0):
                self.assertEqual(self.p.project(self.f, ps, 1.0).distance, 5.0)
            self.assertEqual(self.p.project(self.f, L + 5.0 - 10.0 - 5.0, 1.0).distance, 5.0)
            self.assertEqual(self.p.project(self.f, 5.0 - 10.0 + L, 1.0).distance, 5.0)
            self.assertEqual(self.p.project(self.f, -L - 10.0, 1.0).distance, 5.0)

    def batch_inputs(self):
        rng = np.random.default_rng(2)
        xys = np.column_stack([rng.uniform(0, 100, 12), rng.uniform(-2, 10, 12)])
        ps = rng.uniform(0, self.L, 12)
        dts = rng.uniform(0.1, 3.0, 12)
        ps[2], dts[4], dts[5], dts[6], ps[7] = np.nan, np.nan, 0.0, -1.0, np.inf
        return xys, ps, dts

    def assert_batch_equals_rows(self, out, xys, ps, dts):
        for r in range(len(xys)):
            res = self.p.project(xys[r], ps[r], dts[r])
            self.assertEqual(out["station"][r], res.station)
            self.assertEqual(out["offset"][r], res.offset)
            self.assertEqual(out["distance"][r], res.distance)
            self.assertEqual(out["n_roots"][r], res.n_roots)
            self.assertEqual(out["converged"][r], res.converged)
            self.assertEqual(out["index"][r], res.index)

    def test_batch_equals_single_rows(self):
        xys, ps, dts = self.batch_inputs()
        out = self.p.project_batch(xys, prev_station=ps, dt=dts)
        self.assertEqual(set(out), {"station", "offset", "distance", "n_roots", "converged", "index"})
        self.assert_batch_equals_rows(out, xys, ps, dts)
        out = self.p.project_batch(xys, prev_station=ps[0], dt=1.0)
        self.assert_batch_equals_rows(out, xys, [ps[0]] * 12, [1.0] * 12)
        base = self.p.project_batch(xys)
        for kw in ({}, {"prev_station": ps}, {"dt": dts}):
            out = self.p.project_batch(xys, **kw)
            for key in base:
                np.testing.assert_array_equal(out[key], base[key])

    def test_batch_rejects_wrong_length(self):
        xys, ps, dts = self.batch_inputs()
        with self.assertRaises(ValueError):
            self.p.project_batch(xys, prev_station=ps[:5], dt=dts)
        with self.assertRaises(ValueError):
            self.p.project_batch(xys, prev_station=ps, dt=dts[:5])
        with self.assertRaises(ValueError):
            self.p.project_batch(xys, prev_station=ps.reshape(3, 4), dt=dts)

    def test_batch_rows_are_independent(self):
        xys, ps, dts = self.batch_inputs()
        out = self.p.project_batch(xys, prev_station=ps, dt=dts)
        perm = np.random.default_rng(9).permutation(len(xys))
        shuf = self.p.project_batch(xys[perm], prev_station=ps[perm], dt=dts[perm])
        for key in out:
            np.testing.assert_array_equal(shuf[key], out[key][perm])

    def test_no_root_path_is_unchanged_by_gate_arguments(self):
        self.p._cache.clear()
        with mock.patch.object(self.p, "_candidates", lambda f: np.array([], dtype=int)):
            base = self.p.project(self.f)
            gated = self.p.project(self.f, 10.0, 1.0)
        self.assertFalse(base.converged)
        self.assertTrue(same(base, gated))


class ProjectionCache(unittest.TestCase):
    def setUp(self):
        self.p = NormalProjector(hairpin_loop())

    def test_repeat_fix_is_served_from_the_cache_with_identical_results(self):
        f = np.array([50.0, 2.0])
        first = self.p.project(f)
        with mock.patch.object(self.p, "_evaluate", side_effect=AssertionError("recomputed")):
            again = self.p.project(f.copy())
        self.assertEqual(first.station, again.station)
        self.assertEqual(first.offset, again.offset)
        self.assertEqual(first.index, again.index)

    def test_new_fix_misses_and_is_inserted_under_both_levels(self):
        self.p.project(np.array([50.0, 2.0]))
        self.p.project(np.array([50.0, 3.0]))
        self.p.project(np.array([51.0, 2.0]))
        self.assertEqual(sorted(self.p._cache), [50.0, 51.0])
        self.assertEqual(sorted(self.p._cache[50.0]), [2.0, 3.0])
        self.assertEqual(self.p._cache_size, 3)

    def test_gate_arguments_still_apply_to_a_cached_fix(self):
        f = np.array([50.0, 2.0])
        plain = self.p.project(f)
        gated = self.p.project(f, plain.station + 400.0, 0.1)
        direct = NormalProjector(hairpin_loop()).project(f, plain.station + 400.0, 0.1)
        self.assertEqual(gated.station, direct.station)

    def test_fix_without_candidate_roots_is_cached_as_such(self):
        f = np.array([50.0, 2.0])
        with mock.patch.object(self.p, "_candidates", lambda f: np.array([], dtype=int)):
            a = self.p.project(f)
        with mock.patch.object(self.p, "_candidates", side_effect=AssertionError("recomputed")):
            b = self.p.project(f)
        self.assertFalse(a.converged)
        self.assertEqual((a.station, a.offset), (b.station, b.offset))

    def test_cache_stops_growing_at_the_cap(self):
        with mock.patch("app.processing.normal_projection._CACHE_MAX", 2):
            for x in (10.0, 20.0, 30.0):
                self.p.project(np.array([x, 1.0]))
        self.assertEqual(self.p._cache_size, 2)
        self.assertNotIn(30.0, self.p._cache)

    def test_cached_arrays_are_read_only(self):
        r = self.p.project(np.array([50.0, 2.0]))
        with self.assertRaises(ValueError):
            r.point[0] = 0.0


class Validation(unittest.TestCase):
    def test_rejects_too_few_points(self):
        with self.assertRaises(ValueError):
            NormalProjector(np.array([[0.0, 0.0], [1.0, 0.0]]))

    def test_rejects_repeated_closing_point(self):
        pts, _ = circle(40.0)
        with self.assertRaises(ValueError):
            NormalProjector(np.vstack([pts, pts[:1]]))

    def test_curvature_radius_is_reported(self):
        pts, _ = circle(30.0)
        p = NormalProjector(pts)
        np.testing.assert_allclose(p.radius(), 30.0, rtol=2e-3)


if __name__ == "__main__":
    unittest.main()
