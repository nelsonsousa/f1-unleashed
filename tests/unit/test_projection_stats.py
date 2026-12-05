import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.processing import projection_kernel, projection_stats
from app.processing.normal_projection import NormalProjector
from app.processing.projection_kernel import __main__ as kernel_cli
from app.processing.projection_kernel.stats import SAMPLE_EVERY, SAMPLES_PER_TICK, Stats

REPORT_EVERY_CALLS = SAMPLE_EVERY * SAMPLES_PER_TICK

try:
    import cffi
    import ziglang
    TOOLCHAIN = True
except ImportError:
    TOOLCHAIN = False

PTS = np.array([[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]])


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class CounterBehaviour(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"APP_PROJECTION_STATS": "1"}),
                  mock.patch.object(projection_stats, "metrics_dir", return_value=Path(self.tmp.name)),
                  mock.patch.object(projection_stats, "atexit")):
            p.start()
            self.addCleanup(p.stop)
        projection_stats.reset()
        self.addCleanup(projection_stats.reset)

    def _projector(self, mode, **env):
        with mock.patch.dict(os.environ, {"APP_PROJECTION": mode, **env}):
            return NormalProjector(PTS)

    def _rows(self):
        return {r["backend"]: r for r in projection_stats.get().snapshot()}

    def test_numpy_path_counts_calls_cpu_and_cache(self):
        ticks = iter(range(0, 10 ** 9, 1000))
        patch = mock.patch("app.processing.normal_projection.thread_time_ns", lambda: next(ticks))
        patch.start()
        self.addCleanup(patch.stop)
        p = self._projector("numpy")
        for _ in range(3):
            p.project([5.0, 1.0])
        p.project_with_samples([5.0, 1.0], None, 1.0, 2.0, [])
        p.project_with_samples([6.0, 2.0], None, 1.0, 2.0, [])
        row = self._rows()["numpy"]
        self.assertEqual(row["calls"], 5)
        self.assertEqual(row["sampled"], 1)
        self.assertAlmostEqual(row["mean_us"], 1.0)
        self.assertAlmostEqual(row["cpu_s"], 5e-6)
        self.assertEqual(row["max_us"], 1.0)
        self.assertEqual(row["cache_hits"] + row["cache_misses"], 5)
        self.assertEqual(row["cache_misses"], 2)
        self.assertEqual(row["cache_hits"], 3)
        self.assertNotIn("c", self._rows())

    def test_nested_numpy_calls_are_counted_once(self):
        p = self._projector("numpy")
        with mock.patch.object(p, "_lookup", return_value=None):
            p.project_with_samples([5.0, 1.0], None, 1.0, 2.0, [])
        self.assertEqual(self._rows()["numpy"]["calls"], 1)

    @unittest.skipUnless(TOOLCHAIN, "needs the cffi and ziglang packages to build the library")
    def test_c_path_counts_under_its_own_backend_name(self):
        with tempfile.TemporaryDirectory() as d:
            lib = projection_kernel.build(Path(d) / "libproj.so", force=True)
            with mock.patch.dict(os.environ, {"PROJECTION_KERNEL_LIB": str(lib)}):
                p = self._projector("c")
                for _ in range(4):
                    p.project([5.0, 1.0])
                p.project_with_samples([5.0, 1.0], None, 1.0, 2.0, [])
        rows = self._rows()
        self.assertEqual(rows["c"]["calls"], 5)
        self.assertNotIn("cache_hits", rows["c"])
        self.assertEqual(p._cache_size, 0)

    def test_disabled_records_nothing(self):
        for value in ("0", "false", "off"):
            projection_stats.reset()
            p = self._projector("numpy", APP_PROJECTION_STATS=value)
            self.assertIsNone(p._counter)
            self.assertIsNone(p._stats)
            p.project([5.0, 1.0])
            p.project_with_samples([5.0, 1.0], None, 1.0, 2.0, [])
            with mock.patch.dict(os.environ, {"APP_PROJECTION_STATS": value}):
                self.assertIsNone(projection_stats.get())
        projection_stats.report_final()
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_results_do_not_change_with_stats_on_or_off(self):
        on = self._projector("numpy").project([5.0, 1.0], 3.0, 1.0)
        off = self._projector("numpy", APP_PROJECTION_STATS="0").project([5.0, 1.0], 3.0, 1.0)
        self.assertEqual((on.station, on.offset, on.index), (off.station, off.offset, off.index))

    def test_final_report_writes_log_line_and_metrics_file_once(self):
        p = self._projector("numpy")
        for _ in range(3):
            p.project([5.0, 1.0])
        with self.assertLogs("app.processing.projection_stats", level="INFO") as cm:
            projection_stats.report_final()
            projection_stats.report_final()
        self.assertEqual(len(cm.output), 1)
        self.assertIn("projection stats [numpy] final: calls=3", cm.output[0])
        self.assertIn("share=", cm.output[0])
        self.assertIn("cache_hits=2 cache_misses=1", cm.output[0])
        files = list(Path(self.tmp.name).glob("projection-*.jsonl"))
        self.assertEqual(len(files), 1)
        lines = files[0].read_text().splitlines()
        self.assertEqual(len(lines), 1)
        rec = json.loads(lines[0])
        self.assertEqual((rec["backend"], rec["calls"], rec["final"]), ("numpy", 3, True))
        self.assertEqual(rec["pid"], os.getpid())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(kernel_cli.main(["--stats", self.tmp.name]), 0)
        self.assertIn("backend=numpy final calls=3", buf.getvalue())

    def test_stats_cli_reports_missing_files(self):
        with tempfile.TemporaryDirectory() as d, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(kernel_cli.main(["--stats", d]), 1)
        self.assertIn("no projection stats", err.getvalue())


class Periodic(unittest.TestCase):
    @staticmethod
    def _drive(counter, calls, ns=2000):
        for _ in range(calls):
            if counter.count():
                counter.add(ns)

    def test_report_every_interval_of_activity_only(self):
        clock = Clock()
        got = []
        stats = Stats(sinks=[got.append], interval_s=60.0, clock=clock, process_cpu=lambda: 10.0)
        c = stats.counter("c")
        self._drive(c, REPORT_EVERY_CALLS)
        self.assertEqual(got, [])
        clock.now += 61.0
        self._drive(c, REPORT_EVERY_CALLS)
        self.assertEqual(len(got), 1)
        row = got[0]
        self.assertEqual(row["calls"], (2 * SAMPLES_PER_TICK - 1) * SAMPLE_EVERY + 1)
        self.assertFalse(row["final"])
        self.assertAlmostEqual(row["cpu_s"], row["calls"] * 2000 / 1e9)
        self.assertAlmostEqual(row["mean_us"], 2.0)
        self.assertAlmostEqual(row["share"], row["cpu_s"] / 10.0)
        self._drive(c, REPORT_EVERY_CALLS)
        self.assertEqual(len(got), 1)

    def test_calls_are_exact_and_the_first_call_is_sampled(self):
        stats = Stats(clock=Clock(), process_cpu=lambda: 1.0)
        c = stats.counter("numpy")
        self.assertTrue(c.count())
        c.add(1000)
        for _ in range(SAMPLE_EVERY * 5 + 2):
            if c.count():
                c.add(1000)
        row = stats.snapshot()[0]
        self.assertEqual(row["calls"], SAMPLE_EVERY * 5 + 3)
        self.assertEqual(row["sampled"], 6)

    def test_max_is_the_worst_sampled_call_and_totals_are_exact_across_threads(self):
        import threading
        stats = Stats(clock=Clock(), process_cpu=lambda: 1.0)
        c = stats.counter("numpy")

        def work(n):
            for i in range(n):
                c.add(1000 + (50000 if i == 7 else 0))

        threads = [threading.Thread(target=work, args=(1000,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(c.sampled, 4000)
        self.assertEqual(c.ns, 4000 * 1000 + 4 * 50000)
        self.assertEqual(c.max_ns, 51000)


if __name__ == "__main__":
    unittest.main()
