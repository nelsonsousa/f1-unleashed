import unittest
from unittest import mock

from app.processing import delta_model
from app.processing.delta_model import CarModel, FixTracker
from app.processing.speed_integration import SpeedSample
from tests.unit.test_delta_model_car import xy, make_track


def spy_track():
    track = make_track()
    calls = []

    def project(cxy, prev, dt, t_prev=None, t=None, samples=None):
        calls.append((prev, dt, t_prev, t, samples))
        return 0.0, 0.0

    track.project = project
    return track, calls


class FixTrackerSamples(unittest.TestCase):
    def test_no_previous_fix_does_not_ask_for_samples(self):
        tracker = FixTracker()
        asked = []
        out = tracker.project(lambda c, p, d, **kw: (p, d, kw), (0, 0), 1.0, lambda a, b: asked.append((a, b)))
        self.assertEqual(out, (None, None, {}))
        self.assertEqual(asked, [])

    def test_previous_fix_passes_times_and_samples_as_keywords(self):
        tracker = FixTracker()
        tracker.accept(10.0, 2.0)
        out = tracker.project(lambda c, p, d, **kw: (p, d, kw), (0, 0), 3.0, lambda a, b: ["s", a, b])
        self.assertEqual(out, (10.0, 1.0, {"t_prev": 2.0, "t": 3.0, "samples": ["s", 2.0, 3.0]}))

    def test_three_argument_callable_works_without_samples_fn(self):
        tracker = FixTracker()
        tracker.accept(10.0, 2.0)
        self.assertEqual(tracker.project(lambda c, p, d: (p, d), (0, 0), 3.0), (10.0, 1.0))


class TrackProjectSamples(unittest.TestCase):
    def setUp(self):
        self.track = make_track()
        self.cxy = self.track.calibrate(*xy(300.0))

    def test_without_samples_uses_the_delta_gate_path(self):
        with mock.patch.object(self.track.projector, "project_with_samples") as ps:
            u, off = self.track.project(self.cxy, 280.0, 1.0)
        ps.assert_not_called()
        self.assertAlmostEqual(u, 300.0, delta=0.5)

    def test_with_samples_uses_the_samples_path(self):
        samples = [SpeedSample(0.25 * k, 180.0, None, None, 50, 0) for k in range(-2, 6)]
        u, off = self.track.project(self.cxy, 280.0, 1.0, t_prev=0.0, t=1.0, samples=samples)
        self.assertAlmostEqual(u, 300.0, delta=0.5)
        self.assertIsInstance(off, float)

    def test_with_samples_delegates_to_project_with_samples(self):
        with mock.patch.object(self.track.projector, "project_with_samples") as ps:
            ps.return_value = (mock.Mock(station=7.0, offset=-1.0), None)
            self.assertEqual(self.track.project(self.cxy, 280.0, 1.0, t_prev=0.0, t=1.0, samples=[]), (7.0, -1.0))
        ps.assert_called_once()


class CarModelSamples(unittest.TestCase):
    def feed(self, m, n=6):
        m.on_status(0.0, True)
        for k in range(n):
            m.on_cardata(0.25 * k, 180.0, 40 + k, 3)
        return m

    def test_default_project_receives_samples_with_throttle_and_brake(self):
        track, calls = spy_track()
        m = self.feed(CarModel(track))
        m.on_position(1.5, *xy(0))
        m.on_position(1.6, *xy(5))
        prev, dt, t_prev, t, samples = calls[-1]
        self.assertEqual((t_prev, t), (1.5, 1.6))
        self.assertTrue(all(isinstance(s, SpeedSample) for s in samples))
        self.assertEqual([s.t for s in samples], [0.5, 0.75, 1.0, 1.25])
        self.assertEqual([s.throttle for s in samples], [42, 43, 44, 45])
        self.assertTrue(all(s.brake == 3 and s.rpm is None and s.gear is None for s in samples))
        self.assertTrue(all(s.speed_kmh == 180.0 for s in samples))

    def test_first_fix_has_no_previous_and_no_samples(self):
        track, calls = spy_track()
        m = self.feed(CarModel(track))
        m.on_position(1.5, *xy(0))
        self.assertEqual(calls[0], (None, None, None, None, None))

    def test_custom_three_argument_project_is_called_without_samples(self):
        seen = []

        def project(cxy, prev, dt):
            seen.append((prev, dt))
            return 0.0, 0.0

        m = self.feed(CarModel(make_track(), project=project))
        m.on_position(1.5, *xy(0))
        m.on_position(1.6, *xy(5))
        self.assertEqual(seen[0], (None, None))
        self.assertEqual(len(seen), 2)

    def test_invalid_cardata_is_not_sampled(self):
        track, calls = spy_track()
        m = CarModel(track)
        m.on_status(0.0, True)
        m.on_cardata(0.0, 180.0, 104, 0)
        m.on_cardata(0.25, None, 50, 0)
        m.on_cardata(0.5, 180.0, 50, 0)
        m.on_cardata(0.5, 180.0, 50, 0)
        self.assertEqual([s.t for s in m._window_samples(0.0, 1.0)], [0.5])

    def test_sample_history_is_trimmed_in_step_with_cardata(self):
        m = CarModel(make_track())
        m.on_status(0.0, True)
        n = delta_model._TRIM_CD + 1
        for k in range(n):
            m.on_cardata(0.01 * k, 180.0, 50, 0)
        self.assertEqual(len(m._sp), delta_model._TRIM_CD_KEEP)
        self.assertEqual(len(m._sp), len(m._cd.t))
        self.assertEqual(m._sp[-1].t, m._cd.t[-1])

    def test_end_to_end_samples_path_tracks_the_car(self):
        m = CarModel(make_track())
        m.on_status(0.0, True)
        out = []
        for k in range(40):
            t = 0.24 * k
            out += m.on_cardata(t, 60.0 * 3.6, 50, 0)
            out += m.on_position(t + 0.01, *xy(60.0 * (t + 0.01)))
        out += m.flush()
        self.assertTrue(m._tracker.prev_station is not None)
        self.assertAlmostEqual(m._tracker.prev_station, 60.0 * (0.24 * 39 + 0.01) % m._length, delta=1.0)


if __name__ == "__main__":
    unittest.main()
