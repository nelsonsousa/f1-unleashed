import inspect
import math
import unittest
from unittest import mock

import numpy as np

from app.processing.normal_projection import NormalProjector, Projection

A = 300.0
SCRIPTED_LENGTH = 1000.0


def figure_eight(a=A, spacing=0.5):
    t = np.linspace(0, 2 * math.pi, 400000, endpoint=False)
    xy = np.column_stack([a * np.cos(t), a * np.sin(t) * np.cos(t)])
    seg = np.hypot(*(np.roll(xy, -1, axis=0) - xy).T)
    s = np.concatenate([[0.0], np.cumsum(seg)])
    length = s[-1]
    n = int(round(length / spacing))
    targets = np.arange(n) * length / n
    idx = np.searchsorted(s, targets, side="right") - 1
    return xy[np.minimum(idx, len(xy) - 1)]


def same(a, b):
    for x, y in zip(a, b):
        if isinstance(x, np.ndarray):
            if not np.array_equal(x, y):
                return False
        elif x != y:
            return False
    return True


def mode_name(mode):
    return str(getattr(mode, "name", mode)).upper()


def fresh_samples(t0, t1, speed_kmh=180.0, step=0.25):
    from app.processing.speed_integration import SpeedSample
    out = []
    k = 0
    while t0 + k * step <= t1 + 1e-9:
        out.append(SpeedSample(t=t0 + k * step, speed_kmh=speed_kmh, rpm=9000.0 + 7.0 * k, gear=5,
                               throttle=50.0, brake=0.0))
        k += 1
    return out


def circ(a, b, length):
    d = (a - b) % length
    return min(d, length - d)


def scripted(p, stations, dists):
    n = len(stations)
    out = (np.zeros(n), np.zeros((n, 2)), np.ones((n, 2)), np.ones((n, 2)),
           np.array(dists, dtype=float), np.array(stations, dtype=float))
    return mock.patch.multiple(p, length=SCRIPTED_LENGTH, _candidates=lambda f: np.arange(n), _evaluate=lambda f, idx: out)


class EightCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pts = figure_eight()
        cls.p = NormalProjector(cls.pts)
        cls.L = cls.p.length
        d = np.hypot(cls.pts[:, 0], cls.pts[:, 1])
        i1 = int(d.argmin())
        far = np.abs(np.arange(len(d)) - i1) > 400
        i2 = int(np.where(far, d, np.inf).argmin())
        cls.crossings = (float(cls.p.station[i1]), float(cls.p.station[i2]))

    def case(self, crossing, ahead=1.0, lateral=2.5):
        s_true = (crossing + ahead) % self.L
        i, u = self.p.locate(s_true)
        q = self.p.point_at_segment(i, u)
        t = self.p.tangent_at_segment(i, u)
        n = np.array([-t[1], t[0]])
        return s_true, q + lateral * n

    def test_fixture_nearest_candidate_is_on_the_wrong_leg(self):
        for c in self.crossings:
            with self.subTest(crossing=c):
                s_true, fix = self.case(c)
                plain = self.p.project(fix)
                self.assertGreater(circ(plain.station, s_true, self.L), 100.0)

    def test_integrated_region_rejects_wrong_leg_and_returns_right_leg(self):
        for c in self.crossings:
            with self.subTest(crossing=c):
                s_true, fix = self.case(c)
                proj, sel = self.p.project_with_samples(xy=fix, prev_station=(s_true - 50.0) % self.L,
                                                        t_prev=0.0, t=1.0, samples=fresh_samples(-0.5, 1.0))
                self.assertIsInstance(proj, Projection)
                self.assertLess(circ(proj.station, s_true, self.L), 0.5)
                self.assertEqual(mode_name(sel.mode), "INTEGRATED")

    def test_window_a_on_stale_telemetry_returns_right_leg(self):
        for c in self.crossings:
            with self.subTest(crossing=c):
                s_true, fix = self.case(c)
                proj, sel = self.p.project_with_samples(xy=fix, prev_station=(s_true - 50.0) % self.L,
                                                        t_prev=0.0, t=1.0, samples=[])
                self.assertLess(circ(proj.station, s_true, self.L), 0.5)
                self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_previous_fix_older_than_1_s_with_stale_telemetry_gives_global_nearest_wrong_leg(self):
        s_true, fix = self.case(self.crossings[0])
        proj, sel = self.p.project_with_samples(xy=fix, prev_station=(s_true - 50.0) % self.L,
                                                t_prev=0.0, t=1.5, samples=[])
        self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")
        self.assertTrue(same(proj, self.p.project(fix)))

    def test_no_previous_fix_is_plain_nearest_with_nearest_mode(self):
        s_true, fix = self.case(self.crossings[0])
        proj, sel = self.p.project_with_samples(xy=fix, prev_station=None, t_prev=None, t=1.0,
                                                samples=fresh_samples(-0.5, 1.0))
        self.assertTrue(same(proj, self.p.project(fix)))
        self.assertEqual(mode_name(sel.mode), "NEAREST")

    def test_random_non_fold_fixes_are_bit_identical_to_plain_nearest(self):
        rng = np.random.default_rng(1063)
        samples = fresh_samples(-0.5, 1.0)
        checked = 0
        while checked < 150:
            s_true = float(rng.uniform(0.0, self.L))
            if min(circ(s_true, c, self.L) for c in self.crossings) < 150.0:
                continue
            i, u = self.p.locate(s_true)
            q = self.p.point_at_segment(i, u)
            t = self.p.tangent_at_segment(i, u)
            fix = q + float(rng.uniform(-6.0, 6.0)) * np.array([-t[1], t[0]])
            proj, sel = self.p.project_with_samples(xy=fix, prev_station=(s_true - 50.0) % self.L,
                                                    t_prev=0.0, t=1.0, samples=samples)
            self.assertTrue(same(proj, self.p.project(fix)), s_true)
            expected_mode = "NEAREST_IN_REGION" if len(self.p._candidates(fix)) >= 2 else "NEAREST"
            self.assertEqual(mode_name(sel.mode), expected_mode, s_true)
            checked += 1


class SamplesPathThroughScriptedCandidates(unittest.TestCase):
    def setUp(self):
        pts = figure_eight()
        self.p = NormalProjector(pts)
        self.f = np.array([1.0, 1.0])

    def call(self, stations, dists, samples, prev=500.0, t_prev=0.0, t=1.0):
        with scripted(self.p, stations, dists):
            return self.p.project_with_samples(xy=self.f, prev_station=prev, t_prev=t_prev, t=t, samples=samples)

    def test_integrated_pick_when_global_nearest_is_outside_region(self):
        proj, sel = self.call([700.0, 550.0], [1.0, 4.0], fresh_samples(-0.5, 1.0))
        self.assertEqual(proj.station, 550.0)
        self.assertEqual(mode_name(sel.mode), "INTEGRATED")

    def test_nearest_in_region_when_consistent(self):
        proj, sel = self.call([560.0, 900.0], [3.0, 5.0], fresh_samples(-0.5, 1.0))
        self.assertEqual(proj.station, 560.0)
        self.assertEqual(mode_name(sel.mode), "NEAREST_IN_REGION")

    def test_window_a_pick_on_stale_telemetry(self):
        proj, sel = self.call([900.0, 530.0], [1.0, 3.0], [], t=0.5)
        self.assertEqual(proj.station, 530.0)
        self.assertEqual(mode_name(sel.mode), "WINDOW_A")

    def test_nearest_fallback_when_previous_fix_is_old(self):
        proj, sel = self.call([900.0, 530.0], [1.0, 3.0], [], t=1.1)
        self.assertEqual(proj.station, 900.0)
        self.assertEqual(mode_name(sel.mode), "NEAREST_FALLBACK")

    def test_single_candidate_is_plain_nearest(self):
        proj, sel = self.call([900.0], [2.0], fresh_samples(-0.5, 1.0))
        self.assertEqual(proj.station, 900.0)
        self.assertEqual(mode_name(sel.mode), "NEAREST")

    def test_zero_candidates_use_vertex_fallback_identical_to_project(self):
        f = np.array([1.0, 1.0])
        with mock.patch.object(self.p, "_candidates", lambda x: np.array([], dtype=int)):
            base = self.p.project(f)
            proj, sel = self.p.project_with_samples(xy=f, prev_station=500.0, t_prev=0.0, t=1.0,
                                                    samples=fresh_samples(-0.5, 1.0))
        self.assertFalse(base.converged)
        self.assertTrue(same(base, proj))
        self.assertEqual(mode_name(sel.mode), "NEAREST")


class OldMethodsUnchanged(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p = NormalProjector(figure_eight())
        cls.L = cls.p.length
        d = np.hypot(cls.p.pts[:, 0], cls.p.pts[:, 1])
        i1 = int(d.argmin())
        far = np.abs(np.arange(len(d)) - i1) > 400
        i2 = int(np.where(far, d, np.inf).argmin())
        cls.c1 = float(cls.p.station[i1])
        cls.c2 = float(cls.p.station[i2])

    def fix(self, crossing):
        s_true = (crossing + 1.0) % self.L
        i, u = self.p.locate(s_true)
        q = self.p.point_at_segment(i, u)
        t = self.p.tangent_at_segment(i, u)
        return s_true, q + 2.5 * np.array([-t[1], t[0]])

    def test_project_signature_is_unchanged(self):
        self.assertEqual(list(inspect.signature(NormalProjector.project).parameters),
                         ["self", "xy", "prev_station", "dt"])

    def test_project_batch_signature_is_unchanged(self):
        self.assertEqual(list(inspect.signature(NormalProjector.project_batch).parameters),
                         ["self", "xys", "prev_station", "dt"])

    def test_projection_fields_are_unchanged(self):
        self.assertEqual(Projection._fields, ("station", "point", "tangent", "offset", "distance",
                                              "index", "u", "n_roots", "converged"))

    def test_plain_project_still_picks_the_wrong_leg_at_the_fold(self):
        s_true, fix = self.fix(self.c1)
        self.assertGreater(circ(self.p.project(fix).station, s_true, self.L), 100.0)

    def test_delta_gate_path_without_samples_is_unchanged(self):
        s_true, fix = self.fix(self.c1)
        gated = self.p.project(fix, (s_true - 50.0) % self.L, 1.0)
        self.assertLess(circ(gated.station, s_true, self.L), 0.5)
        far = self.p.project(fix, (s_true - 50.0) % self.L, 0.01)
        none = self.p.project(fix, None, None)
        self.assertTrue(same(none, self.p.project(fix)))
        self.assertIsInstance(far, Projection)

    def test_batch_keys_are_unchanged(self):
        s_true, fix = self.fix(self.c2)
        out = self.p.project_batch(np.array([fix, fix]))
        self.assertEqual(set(out), {"station", "offset", "distance", "n_roots", "converged", "index"})

    def test_new_method_signature_names_the_documented_arguments(self):
        params = list(inspect.signature(NormalProjector.project_with_samples).parameters)
        self.assertEqual(params[:6], ["self", "xy", "prev_station", "t_prev", "t", "samples"])


if __name__ == "__main__":
    unittest.main()
