import math
import unittest

import numpy as np

from app.processing.delta_model import (
    GOOD, INVALID, STALE, AnchorOut, CarModel, FixTracker, TimingTable, Track,
    _Outages, delta_ms, reference_curve)

R = 300.0
CAL = {"rotation_deg": 0.0, "scale": 1.0, "tx": 0.0, "ty": 0.0}


def make_track(sf=0.0, s1=600.0, s2=1200.0):
    th = np.arange(2000) * 2 * math.pi / 2000
    return Track(np.column_stack([R * np.cos(th), R * np.sin(th)]), sf, s1, s2, CAL)


TRACK = make_track()
L = TRACK.length


def xy(s):
    a = s / R
    return round(R * math.cos(a) * 10), round(R * math.sin(a) * 10)


def drive(model, t0, t1, v=60.0, dt=0.24, skip_pos=None, skip_cd=None, bias=None, shift=0.0):
    outs = []
    t = t0
    while t < t1:
        if not (skip_cd and skip_cd(t)):
            outs += model.on_cardata(t + shift, v * 3.6, 50, 0)
        if not (skip_pos and skip_pos(t)):
            b = bias(t) if bias else 0.0
            outs += model.on_position(t + 0.01 + shift, *xy(v * (t + 0.01) + b))
        t += dt
    return outs


def started(**kw):
    m = CarModel(TRACK, **kw)
    m.on_status(0.0, True)
    return m


def true_station(t, v=60.0):
    return (v * t) % L


class NeighbourIntervals(unittest.TestCase):
    def test_zero_and_stale_entries_are_not_neighbours(self):
        fixes = []
        m = CarModel(TRACK, filter_enabled=False, fix_sink=fixes.append)
        m.on_status(0.0, True)
        m.on_cardata(0.0, 100.0, 50, 0)
        m.on_position(0.0, *xy(0))
        m.on_position(0.2, *xy(12))
        m.on_position(0.35, *xy(12))
        m.on_position(0.5, *xy(30))
        m.on_position(0.6, 0, 0)
        m.on_position(0.7, *xy(42))
        m.flush()
        kept = [f for f in fixes if f.code != STALE]
        self.assertEqual([f.t for f in kept], [0.0, 0.2, 0.5, 0.7])
        self.assertTrue(math.isnan(kept[0].dt_prev))
        self.assertAlmostEqual(kept[0].dt_next, 0.2)
        self.assertAlmostEqual(kept[1].dt_prev, 0.2)
        self.assertAlmostEqual(kept[1].dt_next, 0.3)
        self.assertAlmostEqual(kept[2].dt_prev, 0.3)
        self.assertAlmostEqual(kept[2].dt_next, 0.2)
        self.assertTrue(math.isnan(kept[3].dt_next))

    def test_sample_is_released_only_when_next_entry_arrives(self):
        fixes = []
        m = CarModel(TRACK, filter_enabled=False, fix_sink=fixes.append)
        m.on_position(0.0, *xy(0))
        m.on_position(0.2, *xy(12))
        self.assertTrue(math.isnan(fixes[1].dt_next))
        self.assertAlmostEqual(fixes[0].dt_next, 0.2)


class Flags(unittest.TestCase):
    def _codes(self, speed, on_track, second_xy=None):
        fixes = []
        m = CarModel(TRACK, filter_enabled=False, fix_sink=fixes.append)
        m.on_status(0.0, on_track)
        m.on_cardata(0.0, speed, 50, 0)
        m.on_position(0.1, *xy(10))
        m.on_position(0.3, *(second_xy or xy(10)))
        return [f.code for f in fixes]

    def test_far_fix_is_invalid(self):
        fixes = []
        m = CarModel(TRACK, filter_enabled=False, fix_sink=fixes.append)
        m.on_position(0.1, int(400 * 10), 0)
        self.assertEqual(fixes[0].code, INVALID)

    def test_repeated_xy_is_stale_when_on_track_and_moving(self):
        self.assertEqual(self._codes(50.0, True), [GOOD, STALE])

    def test_changed_xy_is_not_stale(self):
        self.assertEqual(self._codes(50.0, True, xy(11)), [GOOD, GOOD])

    def test_slow_car_or_pit_is_not_stale(self):
        self.assertEqual(self._codes(5.0, True), [GOOD, GOOD])
        self.assertEqual(self._codes(50.0, False), [GOOD, GOOD])


class CarDataValidity(unittest.TestCase):
    def test_invalid_samples_are_not_used(self):
        got = []
        m = CarModel(TRACK, filter_enabled=False, cd_sink=lambda t, v: got.append((t, v)))
        m.on_status(0.0, True)
        m.on_cardata(0.1, None, 50, 0)
        m.on_cardata(0.2, 100.0, 101, 0)
        m.on_cardata(0.3, 100.0, 50, 101)
        m.on_cardata(0.4, 0.0, 50, 0)
        self.assertEqual(got, [])
        m.on_cardata(0.5, 100.0, 50, 0)
        m.on_status(0.6, False)
        m.on_cardata(0.7, 0.0, 0, 0)
        self.assertEqual(got, [(0.5, 100.0), (0.7, 0.0)])


class Outages(unittest.TestCase):
    def _log(self, build):
        m = CarModel(TRACK, filter_enabled=False, keep_intervals=True)
        m.on_status(0.0, True)
        build(m)
        return m.intervals

    def test_position_gap_threshold(self):
        long_gap = self._log(lambda m: [m.on_position(0.0, *xy(0)), m.on_position(1.01, *xy(60))])
        short_gap = self._log(lambda m: [m.on_position(0.0, *xy(0)), m.on_position(0.99, *xy(60))])
        self.assertEqual([k for _, _, k in long_gap], ["a"])
        self.assertEqual(short_gap, [])

    def test_cardata_gap_threshold(self):
        gap = self._log(lambda m: [m.on_cardata(0.0, 100.0, 50, 0), m.on_cardata(0.71, 100.0, 50, 0)])
        ok = self._log(lambda m: [m.on_cardata(0.0, 100.0, 50, 0), m.on_cardata(0.69, 100.0, 50, 0)])
        self.assertEqual([k for _, _, k in gap], ["t"])
        self.assertEqual(ok, [])

    def test_invalid_samples_do_not_close_a_cardata_gap(self):
        def build(m):
            m.on_cardata(0.0, 100.0, 50, 0)
            m.on_cardata(0.4, 100.0, 101, 0)
            m.on_cardata(0.8, 100.0, 50, 0)
        self.assertEqual([(a, b) for a, b, _ in self._log(build)], [(0.0, 0.8)])

    def test_stale_run_spans_last_good_to_first_good(self):
        def build(m):
            m.on_cardata(0.0, 100.0, 50, 0)
            m.on_position(0.0, *xy(0))
            for t in (0.24, 0.48, 0.72):
                m.on_position(t, *xy(0))
            m.on_position(0.96, *xy(20))
        self.assertEqual(self._log(build), [(0.0, 0.96, "b")])

    def test_zero_and_invalid_run(self):
        def build(m):
            m.on_position(0.0, *xy(0))
            m.on_position(0.24, 0, 0)
            m.on_position(0.48, 4000, 0)
            m.on_position(0.72, *xy(40))
        self.assertEqual(self._log(build), [(0.0, 0.72, "c")])

    def test_merge_and_strict_inside(self):
        o = _Outages()
        o.add(1.0, 3.0, "a")
        o.add(2.0, 5.0, "t")
        o.add(7.0, 8.0, "c")
        self.assertEqual(o.starts, [1.0, 7.0])
        self.assertEqual(o.ends, [5.0, 8.0])
        self.assertFalse(o.inside(1.0))
        self.assertTrue(o.inside(1.5))
        self.assertFalse(o.inside(5.0))
        self.assertTrue(o.overlaps(4.0, 6.0))
        self.assertFalse(o.overlaps(5.0, 6.0))

    def test_cardata_gap_drops_anchors_and_resumes_without_snap(self):
        m = started()
        outs = drive(m, 0.0, 60.0, skip_cd=lambda t: 20.0 <= t < 30.5)
        inside = [o for o in outs if 20.3 < o.t < 30.4]
        self.assertEqual(inside, [])
        after = [o for o in outs if o.t >= 30.5]
        self.assertTrue(after[0].resumed)
        self.assertFalse(after[0].snapped)
        self.assertLess(abs(after[0].station - true_station(after[0].t)), 0.5)

    def test_long_gap_resumes_without_snap(self):
        m = started()
        outs = drive(m, 0.0, 120.0, skip_cd=lambda t: 20.0 <= t < 91.5)
        self.assertEqual([o for o in outs if 20.3 < o.t < 91.4], [])
        after = [o for o in outs if o.t >= 91.5]
        self.assertTrue(after[0].resumed)
        self.assertFalse(after[0].snapped)
        self.assertLess(abs(after[0].station - true_station(after[0].t)), 0.5)


class Anchors(unittest.TestCase):
    def _run(self, times):
        m = started()
        outs = []
        for i in range(0, 80):
            outs += m.on_cardata(i * 0.1, 216.0, 50, 0)
        for t in times:
            outs += m.on_position(t, *xy(60.0 * t))
        return outs

    def test_dt_next_bound_is_two_seconds_inclusive(self):
        times = [0.25 * k for k in range(11)] + [4.5, 6.51]
        ts = [o.t for o in self._run(times)]
        self.assertIn(2.5, ts)
        self.assertNotIn(4.5, ts)

    def test_anchors_are_ordered_by_corrected_time(self):
        table = TimingTable({(12, 12): {250: 30}})
        m = started(table=table)
        outs = []
        for i in range(0, 120):
            outs += m.on_cardata(i * 0.1, 216.0, 50, 0)
        times, t = [], 0.0
        for k in range(14):
            times.append(round(t, 2))
            t += 0.12 if k == 2 else 0.24
        for t in times:
            outs += m.on_position(t, *xy(60.0 * t))
        tks = [o.tk for o in outs]
        self.assertEqual(tks, sorted(tks))
        order = [o.t for o in outs]
        self.assertLess(order.index(0.48), order.index(0.24))

    def test_no_anchor_before_cardata_arrives(self):
        m = started()
        outs = []
        for t in (0.0, 0.25, 0.5, 0.75, 1.0):
            outs += m.on_position(t, *xy(60.0 * t))
        self.assertEqual(outs, [])


class Filter(unittest.TestCase):
    def test_perfect_fixes_track_the_truth(self):
        m = started()
        outs = drive(m, 0.0, 40.0)
        self.assertGreater(len(outs), 100)
        self.assertTrue(outs[0].snapped)
        for o in outs:
            self.assertLess(abs(o.station - true_station(o.t) + (L if true_station(o.t) - o.station > L / 2 else 0)), 0.3)

    def test_constant_fix_bias_converges_with_ratio_point_eight(self):
        m = started()
        outs = drive(m, 0.0, 12.0, bias=lambda t: 5.0 if t >= 3.0 else 0.0)
        biased = [o for o in outs if o.t >= 3.0 + 0.01]
        for n, o in enumerate(biased[:8], start=1):
            err = o.station - true_station(o.t)
            self.assertAlmostEqual(err, 5.0 * (1 - 0.8 ** n), delta=0.3)

    def test_resume_after_cardata_gap_uses_gain_point_two_without_snap(self):
        m = started()
        outs = drive(m, 0.0, 12.0, skip_cd=lambda t: 6.0 <= t < 7.5, bias=lambda t: 5.0 if t >= 7.0 else 0.0)
        first = next(o for o in outs if o.t >= 7.5)
        self.assertTrue(first.resumed)
        self.assertFalse(first.snapped)
        self.assertAlmostEqual(first.station - true_station(first.t), 1.0, delta=0.3)

    def test_k_path_scales_the_prediction(self):
        steady = {}
        for k in (1.0, 1.05):
            m = started(k_path=k)
            outs = drive(m, 0.0, 30.0)
            steady[k] = np.mean([o.station - true_station(o.t) for o in outs[-40:]])
        self.assertLess(abs(steady[1.0]), 0.3)
        self.assertAlmostEqual(steady[1.05], 0.8 * 0.05 * 60 * 0.24 / 0.2, delta=0.5)

    def test_time_shift_changes_nothing(self):
        a = drive(started(), 0.0, 20.0)
        b = drive(started(), 0.0, 20.0, shift=1000.0)
        self.assertEqual(len(a), len(b))
        for x, y in zip(a, b):
            self.assertAlmostEqual(x.station, y.station, places=6)
            self.assertEqual(x.lap, y.lap)

    def test_snap_after_pit_but_not_after_a_long_gap(self):
        m = started()
        drive(m, 0.0, 10.0)
        m.on_status(10.0, False)
        m.on_status(10.1, True)
        m.on_status(10.2, True, rejoined=True)
        outs = drive(m, 10.0, 14.0)
        self.assertTrue(any(o.snapped for o in outs))
        m2 = started()
        drive(m2, 0.0, 10.0)
        o2 = drive(m2, 10.0, 14.0)
        self.assertFalse(any(o.snapped for o in o2))
        m3 = started()
        drive(m3, 0.0, 10.0)
        o3 = drive(m3, 45.0, 50.0, skip_cd=None)
        self.assertFalse(o3[0].snapped)


class PitRejoin(unittest.TestCase):
    def test_pit_out_track_snaps_only_at_track(self):
        m = started()
        drive(m, 0.0, 10.0)
        m.on_status(10.0, False)
        m.on_status(10.1, True)
        before = drive(m, 10.0, 12.0)
        self.assertTrue(before)
        self.assertFalse(any(o.snapped for o in before))
        m.on_status(12.0, True, rejoined=True)
        after = drive(m, 12.0, 15.0)
        self.assertEqual([o.snapped for o in after].count(True), 1)
        self.assertTrue(after[0].snapped)


class LapRecords(unittest.TestCase):
    def test_lap_zero_and_elapsed_on_a_clean_run(self):
        m = started()
        outs = drive(m, 0.0, 80.0)
        laps = {r.lap: r for r in m.pop_closed_laps()}
        self.assertIn(1, laps)
        t0 = laps[1].t0
        self.assertAlmostEqual(t0, L / 60.0 + 0.0, delta=0.05)
        el = laps[1].elapsed_ms()
        ng = TRACK.grid_count
        self.assertAlmostEqual(el[ng - 1], L / 60.0 * 1000, delta=60)
        self.assertAlmostEqual(el[ng], TRACK.s1 / 60.0 * 1000, delta=60)
        last = outs[-1]
        self.assertEqual(last.lap, int(math.floor(60.0 * last.t / L)))

    def test_curve_is_non_decreasing_in_station(self):
        m = started()
        drive(m, 0.0, 80.0)
        rec = m.pop_closed_laps()[-1]
        order = np.argsort(TRACK.eval_stations, kind="stable")
        el = rec.el_t[order]
        el = el[np.isfinite(el)]
        self.assertTrue(np.all(np.diff(el) >= 0))

    def test_boundary_inside_a_position_outage_is_interpolated_in_d(self):
        m = started()
        outs = drive(m, 0.0, 60.0, skip_pos=lambda t: 30.0 <= t < 33.0)
        self.assertEqual([o for o in outs if 29.9 < o.t < 33.0], [])
        rec = m.laps[1] if 1 in m.laps else [r for r in m.pop_closed_laps() if r.lap == 1][0]
        self.assertTrue(rec.t0_interp)
        self.assertAlmostEqual(rec.t0, L / 60.0, delta=0.06)

    def test_tail_is_extrapolated_only_up_to_the_outage_start(self):
        m = started()
        drive(m, 0.0, 14.0, skip_pos=lambda t: 10.0 <= t < 13.5)
        rec = m.laps[0]
        st = TRACK.eval_stations
        filled = st[np.isfinite(rec.el_t)]
        self.assertLess(filled.max(), 60.0 * 10.0 + 5.0)
        self.assertGreater(filled.max(), 60.0 * 9.0)


class Reference(unittest.TestCase):
    def setUp(self):
        self.st = TRACK.eval_stations
        self.el = self.st / 60.0 * 1000.0
        self.sa1 = TRACK.s1 / 60.0 * 1000.0
        self.sa2 = (TRACK.s2 - TRACK.s1) / 60.0 * 1000.0
        self.lap = L / 60.0 * 1000.0

    def _anchor(self, s, elapsed):
        return AnchorOut(0.0, 0.0, 3, s, elapsed, False, False)

    def test_curve_passes_through_official_points_with_offsets(self):
        ref = reference_curve(TRACK, self.el, self.sa1, self.sa2, self.lap, 30.0, -40.0)
        self.assertAlmostEqual(ref.at(TRACK.s1), self.sa1 + 30.0, places=6)
        self.assertAlmostEqual(ref.at(TRACK.s2), self.sa1 + self.sa2 - 40.0, places=6)
        self.assertAlmostEqual(ref.at(L), self.lap, places=6)
        self.assertAlmostEqual(ref.at(0.0), 0.0, places=6)

    def test_missing_values_at_line_and_sectors_are_replaced(self):
        el = self.el.copy()
        ng = TRACK.grid_count
        el[[ng - 1, ng, ng + 1]] = np.nan
        ref = reference_curve(TRACK, el, self.sa1, self.sa2, self.lap, 0.0, 0.0)
        self.assertAlmostEqual(ref.at(L), self.lap, places=6)
        self.assertAlmostEqual(ref.at(TRACK.s1), self.sa1, places=6)

    def test_own_lap_gives_zero_delta_everywhere(self):
        ref = reference_curve(TRACK, self.el, self.sa1, self.sa2, self.lap)
        for s in (0.0, 123.0, TRACK.s1, 1500.0, L):
            self.assertAlmostEqual(delta_ms(ref, self._anchor(s, s / 60.0 * 1000.0)), 0.0, places=4)

    def test_end_delta_does_not_depend_on_b(self):
        elb = self.st / 59.0 * 1000.0
        ends = []
        for b1, b2 in ((0.0, 0.0), (30.0, -40.0)):
            ref = reference_curve(TRACK, self.el, self.sa1, self.sa2, self.lap, b1, b2)
            ends.append(delta_ms(ref, self._anchor(L, float(elb[TRACK.grid_count - 1]))))
        self.assertAlmostEqual(ends[0], ends[1], places=6)
        self.assertAlmostEqual(ends[0], L / 59.0 * 1000 - self.lap, places=6)

    def test_no_complete_reference_gives_none(self):
        self.assertIsNone(reference_curve(TRACK, self.el, None, self.sa2, self.lap))
        self.assertIsNone(reference_curve(TRACK, self.el, self.sa1, None, self.lap))
        self.assertIsNone(reference_curve(TRACK, self.el, self.sa1, self.sa2, None))
        self.assertIsNone(reference_curve(TRACK, None, self.sa1, self.sa2, self.lap))
        self.assertIsNone(delta_ms(None, self._anchor(10.0, 5.0)))

    def test_no_elapsed_gives_none(self):
        ref = reference_curve(TRACK, self.el, self.sa1, self.sa2, self.lap)
        self.assertIsNone(delta_ms(ref, self._anchor(10.0, None)))


class GateState(unittest.TestCase):
    def test_only_accepted_fixes_update_the_gate_state(self):
        calls = []

        def spy(cxy, prev, dt):
            calls.append((prev, dt))
            far = cxy[0] > 5000
            return cxy[0] % L, (50.0 if far else 0.0)

        m = CarModel(TRACK, project=spy, filter_enabled=False)
        m.on_status(0.0, True)
        m.on_cardata(0.0, 100.0, 50, 0)
        m.on_position(1.0, 1000, 0)
        m.on_position(1.5, 1000, 0)
        m.on_position(2.0, 0, 0)
        m.on_position(2.5, 99999, 0)
        m.on_position(3.0, 2000, 0)
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0], (None, None))
        self.assertEqual(calls[1][0], calls[2][0])
        self.assertAlmostEqual(calls[1][1], 0.5)
        self.assertAlmostEqual(calls[2][1], 1.5)
        self.assertAlmostEqual(calls[3][1], 2.0)
        self.assertAlmostEqual(calls[3][0], 100.0 % L)

    def test_cars_do_not_share_state(self):
        a, b = FixTracker(), FixTracker()
        a.accept(10.0, 1.0)
        self.assertIsNone(b.prev_station)
        got = []
        a.project(lambda c, p, d: got.append((p, d)) or (0.0, 0.0), (0, 0), 3.0)
        b.project(lambda c, p, d: got.append((p, d)) or (0.0, 0.0), (0, 0), 3.0)
        self.assertEqual(got, [(10.0, 2.0), (None, None)])
        a.reset()
        self.assertIsNone(a.prev_station)

    def test_sf_marker_offset_defines_station_zero(self):
        tr = make_track(sf=2.0, s1=602.0, s2=1202.0)
        self.assertAlmostEqual(tr.lap_station(2.0), 0.0)
        self.assertAlmostEqual(tr.s1, 600.0)
        self.assertAlmostEqual(tr.lap_station(0.0), tr.length - 2.0)


if __name__ == "__main__":
    unittest.main()
