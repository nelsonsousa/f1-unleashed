import logging
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.processing import normal_projection, projection_kernel
from app.processing.normal_projection import NormalProjector, Projection
from app.processing.speed_integration import SpeedSample

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "projection_baku_calls.npz"
RECORDED_TOL = np.array([1e-3, 1e-3, 1e-3, 1e-7, 1e-3, 1e-3, 1e-6, 1e-6])
MODES = {2: "NEAREST", 3: "NEAREST_IN_REGION", 4: "INTEGRATED", 5: "WINDOW_A", 6: "NEAREST_FALLBACK"}

try:
    import cffi
    import ziglang
    TOOLCHAIN = True
except ImportError:
    TOOLCHAIN = False


def _opt(v):
    return None if math.isnan(v) else float(v)


def _samples(rows):
    return [SpeedSample(*[_opt(v) for v in row]) for row in rows]


def _fields(res):
    return (res.station, res.offset, res.distance, res.u, res.index, res.n_roots, res.converged,
            res.point.tolist(), res.tangent.tolist())


def _same(a, b):
    return all(np.array_equal(np.asarray(x, dtype=float), np.asarray(y, dtype=float), equal_nan=True)
               for x, y in zip(_fields(a), _fields(b)))


def _projector(mode, pts):
    with mock.patch.dict(os.environ, {"APP_PROJECTION": mode}):
        return NormalProjector(pts)


@unittest.skipUnless(TOOLCHAIN, "needs the cffi and ziglang packages to build the library")
class KernelMatchesNumpy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        lib = projection_kernel.build(Path(cls._tmp.name) / "libproj_test.so", force=True)
        cls._env = mock.patch.dict(os.environ, {"PROJECTION_KERNEL_LIB": str(lib)})
        cls._env.start()
        z = np.load(FIXTURE)
        cls.z = {k: z[k] for k in z.files}
        off = np.concatenate([[0], np.cumsum(cls.z["samp_n"])])
        cls.samples = [cls.z["samp"][off[i]:off[i + 1]] for i in range(len(off) - 1)]
        cls.ref = _projector("numpy", cls.z["pts"])
        cls.fast = _projector("c", cls.z["pts"])

    @classmethod
    def tearDownClass(cls):
        cls._env.stop()
        cls._tmp.cleanup()

    def test_fixture_covers_the_recorded_selection_modes_and_a_nan_prev(self):
        z = self.z
        modes = {int(m) for m in z["out"][:, 11]}
        self.assertEqual(modes, {2, 3, 5, 6})
        self.assertTrue(np.isnan(z["prev"]).any())
        self.assertTrue(any(len(s) == 0 for s in self.samples))

    def test_project_with_samples_equals_numpy_on_recorded_calls(self):
        z = self.z
        self.assertIsNone(self.ref._fast)
        self.assertIsNotNone(self.fast._fast)
        for i in range(len(z["xy"])):
            args = (z["xy"][i], _opt(z["prev"][i]), float(z["t_prev"][i]), float(z["t"][i]), _samples(self.samples[i]))
            want, want_sel = self.ref.project_with_samples(*args)
            got, got_sel = self.fast.project_with_samples(*args)
            self.assertTrue(_same(want, got), f"call {i}: {_fields(want)} != {_fields(got)}")
            self.assertEqual(want_sel.mode, got_sel.mode, f"call {i}")
            self.assertIsNone(got_sel.index)
            self.assertEqual(got_sel.mode, MODES[int(z["out"][i, 11])], f"call {i}")

    def test_kernel_equals_the_numpy_output_recorded_with_the_trace(self):
        z = self.z
        for i in range(len(z["xy"])):
            got, _ = self.fast.project_with_samples(z["xy"][i], _opt(z["prev"][i]), float(z["t_prev"][i]),
                                                    float(z["t"][i]), _samples(self.samples[i]))
            rec = z["out"][i]
            values = np.array([got.station, got.offset, got.distance, got.u, *got.point, *got.tangent])
            close = np.isclose(values, rec[:8], rtol=0.0, atol=RECORDED_TOL, equal_nan=True)
            self.assertTrue(close.all(), f"call {i}: {values.tolist()} != {rec[:8].tolist()}")
            self.assertTrue(np.array_equal([got.index, got.n_roots, got.converged], rec[8:11], equal_nan=True),
                            f"call {i}")

    def test_project_equals_numpy_for_gate_and_nan_arguments(self):
        z = self.z
        rng = np.random.default_rng(7)
        cases = []
        for i in range(0, len(z["xy"]), 4):
            xy, prev = z["xy"][i], _opt(z["prev"][i])
            dt = float(z["t"][i] - z["t_prev"][i])
            far = xy + rng.normal(scale=400.0, size=2)
            cases += [(xy, prev, dt), (xy, prev, None), (xy, None, dt), (far, prev, dt), (far, None, None),
                      (xy, prev, 0.0), (xy, prev, -1.5), (xy, prev, math.nan), (xy, math.nan, dt),
                      (xy, prev, 1e-6), (xy, prev, 1e6)]
        for n, (xy, prev, dt) in enumerate(cases):
            want = self.ref.project(xy, prev, dt)
            got = self.fast.project(xy, prev, dt)
            self.assertTrue(_same(want, got), f"case {n}: {xy} {prev} {dt}")

    def test_samples_with_none_and_nan_fields_equal_numpy(self):
        z = self.z
        xy, prev = z["xy"][5], 1000.0
        t_prev, t = 100.0, 100.4
        samples = [SpeedSample(99.9, None), SpeedSample(100.0, 200.0, None, None, None, None),
                   SpeedSample(100.1, math.nan, 9000.0, 5, 100.0, 0.0), SpeedSample(100.2, 250.0, 9500.0, 6, 99.0, 0.0),
                   SpeedSample(100.3, 255.0), SpeedSample(100.45, 260.0, 9600.0, 6, 100.0, 0.0)]
        want = self.ref.project_with_samples(xy, prev, t_prev, t, samples)
        got = self.fast.project_with_samples(xy, prev, t_prev, t, samples)
        self.assertTrue(_same(want[0], got[0]))
        self.assertEqual(want[1].mode, got[1].mode)
        want = self.ref.project_with_samples(xy, prev, t_prev, t, [])
        got = self.fast.project_with_samples(xy, prev, t_prev, t, [])
        self.assertTrue(_same(want[0], got[0]))
        self.assertEqual(want[1].mode, got[1].mode)

    def test_result_types_match_the_numpy_path(self):
        z = self.z
        got, sel = self.fast.project_with_samples(z["xy"][0], None, 1.0, 2.0, [])
        self.assertIsInstance(got, Projection)
        self.assertIs(type(got.station), float)
        self.assertIs(type(got.index), int)
        self.assertIs(type(got.converged), bool)
        self.assertEqual(got.point.shape, (2,))
        self.assertEqual(got.tangent.shape, (2,))

    def test_c_path_has_no_cache_and_numpy_path_has_one(self):
        z = self.z
        ref = _projector("numpy", z["pts"])
        fast = _projector("c", z["pts"])
        for i in range(20):
            ref.project(z["xy"][i], None, None)
            fast.project(z["xy"][i], None, None)
        self.assertGreater(ref._cache_size, 0)
        self.assertEqual(fast._cache_size, 0)
        self.assertEqual(fast._cache, {})


class Selection(unittest.TestCase):
    PTS = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])

    def setUp(self):
        self._announced = mock.patch.object(normal_projection, "_announced", set())
        self._announced.start()
        self.addCleanup(self._announced.stop)

    def _env(self, **kw):
        env = mock.patch.dict(os.environ, kw)
        env.start()
        self.addCleanup(env.stop)

    def test_missing_library_selects_numpy_and_logs_it_once(self):
        self._env(APP_PROJECTION="auto", PROJECTION_KERNEL_LIB="/nonexistent/libproj.so")
        with self.assertLogs("app.processing.normal_projection", level="WARNING") as cm:
            a = NormalProjector(self.PTS)
            b = NormalProjector(self.PTS)
        self.assertIsNone(a._fast)
        self.assertIsNone(b._fast)
        self.assertEqual(len(cm.records), 1)
        self.assertIn("projection backend: numpy", cm.output[0])
        self.assertIn("unavailable", cm.output[0])
        want = _projector("numpy", self.PTS).project([5.0, 1.0])
        self.assertTrue(_same(want, a.project([5.0, 1.0])))

    def test_missing_library_is_a_clear_error_when_c_is_forced(self):
        self._env(APP_PROJECTION="c", PROJECTION_KERNEL_LIB="/nonexistent/libproj.so")
        with self.assertRaisesRegex(RuntimeError, "APP_PROJECTION=c"):
            NormalProjector(self.PTS)

    def test_corrupt_library_selects_numpy(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "libproj.so"
            bad.write_bytes(b"not a shared object")
            self._env(APP_PROJECTION="auto", PROJECTION_KERNEL_LIB=str(bad))
            with self.assertLogs("app.processing.normal_projection", level="WARNING"):
                self.assertIsNone(NormalProjector(self.PTS)._fast)

    def test_numpy_switch_never_loads_the_library(self):
        self._env(APP_PROJECTION="numpy")
        with mock.patch.object(projection_kernel, "load", side_effect=AssertionError("loaded")):
            with self.assertLogs("app.processing.normal_projection", level="INFO") as cm:
                self.assertIsNone(NormalProjector(self.PTS)._fast)
        self.assertIn("forced by APP_PROJECTION", cm.output[0])

    def test_unknown_value_warns_and_behaves_as_auto(self):
        self._env(APP_PROJECTION="fortran")
        backend = mock.Mock()
        backend.bind.return_value = lambda *a: None
        backend.path = "x"
        with mock.patch.object(projection_kernel, "load", return_value=backend):
            with self.assertLogs("app.processing.normal_projection", level="WARNING") as cm:
                self.assertIsNotNone(NormalProjector(self.PTS)._fast)
        self.assertIn("not one of", cm.output[0])

    def test_default_is_auto(self):
        self._env(APP_PROJECTION="x")
        os.environ.pop("APP_PROJECTION")
        backend = mock.Mock()
        backend.bind.return_value = lambda *a: None
        backend.path = "x"
        with mock.patch.object(projection_kernel, "load", return_value=backend):
            self.assertIsNotNone(NormalProjector(self.PTS)._fast)

    @unittest.skipUnless(TOOLCHAIN, "needs the cffi and ziglang packages to build the library")
    def test_c_and_auto_select_the_compiled_library_and_say_so(self):
        with tempfile.TemporaryDirectory() as d:
            lib = projection_kernel.build(Path(d) / "libproj.so", force=True)
            for mode in ("c", "auto"):
                normal_projection._announced.clear()
                self._env(APP_PROJECTION=mode, PROJECTION_KERNEL_LIB=str(lib))
                with self.assertLogs("app.processing.normal_projection", level="INFO") as cm:
                    p = NormalProjector(self.PTS)
                self.assertIsNotNone(p._fast, mode)
                self.assertIn("projection backend: c", cm.output[0])

    def test_build_failure_is_loud(self):
        with mock.patch("subprocess.run", side_effect=__import__("subprocess").CalledProcessError(1, "zig")):
            with self.assertRaises(Exception):
                projection_kernel.build(Path(tempfile.gettempdir()) / "never_built.so", force=True)


if __name__ == "__main__":
    logging.basicConfig()
    unittest.main()
