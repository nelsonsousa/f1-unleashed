import unittest
from unittest import mock

from app.services.trackmap_pure import extract_markers as em

P = (100.0, 120.0)
EDGE = (100.0, 108.0)
SINGAPORE_FAR_CENTROID = (134.28, -296.9)


def _centerline_points():
    pts = []
    for x in range(0, 300, 10):
        pts.append((float(x), 120.0))
    for y in range(120, 300, 10):
        pts.append((300.0, float(y)))
    for x in range(300, 0, -10):
        pts.append((float(x), 300.0))
    for y in range(300, 120, -10):
        pts.append((0.0, float(y)))
    return pts


def _icon():
    def pt(x, y):
        return {"x": x, "y": y}

    a0, a1, a2 = pt(100.0, 84.0), pt(99.7, 84.0), pt(100.3, 84.0)
    b0, b1, b2 = pt(100.0, 96.0), pt(99.7, 96.0), pt(100.3, 96.0)
    c0, c1, c2 = pt(100.0, 108.0), pt(99.7, 108.0), pt(100.3, 108.0)
    small = [[a1, a2, b0], [b1, b2, c0], [c1, c2, a0]]
    large = [
        [pt(110.0, 80.0), pt(130.0, 80.0), pt(110.0, 100.0)],
        [pt(130.0, 100.0), pt(130.0, 80.0), pt(110.0, 100.0)],
    ]
    return {
        "bbox": {"x0": 99.7, "y0": 80.0, "x1": 130.0, "y1": 108.0},
        "triangles": small + large,
    }


def _track_object(s1=320.0, s2=320.0, s3=320.0, track_length=960.0):
    return {
        "centerline": {"points": [{"x": x, "y": y} for x, y in _centerline_points()]},
        "trackData": {
            "trackLength": track_length,
            "sectorLength": {"S1": {"length": s1}, "S2": {"length": s2}, "S3": {"length": s3}},
        },
        "controlLineIcon": _icon(),
        "controlLinePosition": {"x": P[0], "y": P[1]},
    }


def _bar(x0, y0, x1, y1, angle=90.0):
    tri_a = ((x0, y0), (x1, y0), (x1, y1))
    tri_b = ((x0, y0), (x0, y1), (x1, y1))
    long_side = max(x1 - x0, y1 - y0)
    short_side = min(x1 - x0, y1 - y0)
    return em.MarkerCandidate(
        tris=[tri_a, tri_b],
        bbox=(x0, y0, x1, y1),
        centroid=((x0 + x1) / 2.0, (y0 + y1) / 2.0),
        long_side=long_side,
        short_side=short_side,
        ratio=long_side / short_side,
        long_axis_angle_deg=angle,
        nearest_centerline_distance=0.0,
        perpendicular_deviation_deg=0.0,
        nearest_label_text=None,
        nearest_label_distance=None,
        identified_role=None,
    )


def _sf_bar(y0=108.0, y1=126.0, x=100.0):
    return _bar(x - 0.5, y0, x + 0.5, y1)


def _s1_bar():
    return _bar(299.5, 233.0, 300.5, 247.0, angle=90.0)


def _s2_bar():
    return _bar(33.0, 299.5, 47.0, 300.5, angle=0.0)


def _t_bar():
    return _bar(-0.5, 193.0, 0.5, 207.0, angle=90.0)


def _far_bar():
    cx, cy = SINGAPORE_FAR_CENTROID
    return _bar(cx - 6.1, cy - 4.0, cx + 6.1, cy + 4.0, angle=64.3)


def _elements_for(pool):
    tri_to_obj = {}
    elements = []
    for cand in pool:
        for tri in cand.tris:
            obj = {"fill": True, "non_stroking_color": 0.0, "pts": list(tri)}
            tri_to_obj[tri] = obj
            elements.append(obj)
    return elements, tri_to_obj


def _ids(excluded):
    if excluded is None:
        return []
    if isinstance(excluded, em.MarkerCandidate):
        return [id(excluded)]
    return [id(c) for c in excluded]


def _resolve(pool):
    return em._resolve_control_line(_track_object(), [], _centerline_points(), pool)


def _run_extract(pool, **sectors):
    elements, tri_to_obj = _elements_for(pool)
    state = {"trackObject": _track_object(**sectors), "elementsObject": elements}
    with mock.patch.object(em, "_build_marker_candidate_pool", return_value=(pool, tri_to_obj)):
        out = em.extract_markers(state)
    return out, elements


def _xy(d):
    return (d["x"], d["y"])


class PoleLineContract(unittest.TestCase):
    def test_resolve_pole_line_returns_reference_direction_edge_intersection(self):
        tris = em._triangles_of(_icon())
        result = em._resolve_pole_line(tris, _centerline_points(), (114.85, 94.0))
        self.assertEqual(len(result), 4)
        reference, direction, edge, intersection = result
        self.assertAlmostEqual(reference[0], 100.0, places=6)
        self.assertAlmostEqual(reference[1], 96.0, places=6)
        self.assertAlmostEqual(direction, 90.0, places=6)
        self.assertAlmostEqual(edge[0], EDGE[0], places=6)
        self.assertAlmostEqual(edge[1], EDGE[1], places=6)
        self.assertAlmostEqual(intersection[0], P[0], places=6)
        self.assertAlmostEqual(intersection[1], P[1], places=6)


class AlwaysComputed(unittest.TestCase):
    def _assert_computed_at_p(self, pool):
        point, source, excluded = _resolve(pool)
        self.assertEqual(source, "computed")
        self.assertAlmostEqual(point[0], P[0], places=6)
        self.assertAlmostEqual(point[1], P[1], places=6)
        return excluded

    def test_empty_pool_returns_p_computed(self):
        excluded = self._assert_computed_at_p([])
        self.assertFalse(excluded)

    def test_far_collinear_marker_singapore_shape_returns_p_computed(self):
        far = _far_bar()
        excluded = self._assert_computed_at_p([far])
        self.assertEqual(_ids(excluded), [])

    def test_marker_at_p_returns_p_computed_not_marker_centroid(self):
        bar = _sf_bar(y0=108.0, y1=126.0)
        self.assertNotEqual(bar.centroid, P)
        self._assert_computed_at_p([bar])

    def test_singapore_far_marker_distance_from_p_is_about_418(self):
        far = _far_bar()
        dx = far.centroid[0] - P[0]
        dy = far.centroid[1] - P[1]
        self.assertAlmostEqual((dx * dx + dy * dy) ** 0.5, 418.33, delta=0.1)

    def test_marker_at_p_and_far_marker_together_still_return_p(self):
        self._assert_computed_at_p([_far_bar(), _sf_bar()])

    def test_unrelated_roles_in_pool_return_p_computed(self):
        pool = [_s1_bar(), _s2_bar(), _t_bar()]
        excluded = self._assert_computed_at_p(pool)
        self.assertEqual(_ids(excluded), [])


class ExclusionCriterion(unittest.TestCase):
    def _check(self, bar, expect_excluded):
        pool = [bar]
        point, source, excluded = _resolve(pool)
        self.assertEqual(source, "computed")
        self.assertAlmostEqual(point[0], P[0], places=6)
        self.assertAlmostEqual(point[1], P[1], places=6)
        self.assertEqual(_ids(excluded), [id(bar)] if expect_excluded else [])
        return excluded

    def test_marker_on_pole_touching_edge_is_excluded(self):
        excluded = self._check(_sf_bar(y0=108.0, y1=126.0), True)
        self.assertIsInstance(excluded, list)

    def test_marker_whose_bbox_touches_edge_but_centroid_is_far_is_excluded(self):
        bar = _bar(99.5, 108.0, 100.5, 126.0)
        self.assertGreater(abs(bar.centroid[1] - EDGE[1]), 5.0)
        self._check(bar, True)

    def test_marker_bbox_4_99_from_edge_track_side_is_excluded(self):
        self._check(_bar(99.5, 108.0 + 4.99, 100.5, 108.0 + 4.99 + 14.0), True)

    def test_marker_bbox_5_01_from_edge_track_side_is_not_excluded(self):
        self._check(_bar(99.5, 108.0 + 5.01, 100.5, 108.0 + 5.01 + 14.0), False)

    def test_marker_bbox_4_99_from_edge_flag_side_is_excluded(self):
        self._check(_bar(99.5, 103.01 - 14.0, 100.5, 103.01), True)

    def test_marker_bbox_5_01_from_edge_flag_side_is_not_excluded(self):
        self._check(_bar(99.5, 102.99 - 14.0, 100.5, 102.99), False)

    def test_marker_perpendicular_4_99_from_pole_line_is_excluded(self):
        self._check(_bar(104.49, 100.0, 105.49, 116.0), True)

    def test_marker_perpendicular_5_01_from_pole_line_is_not_excluded(self):
        self._check(_bar(104.51, 100.0, 105.51, 116.0), False)

    def test_marker_near_far_tip_of_pole_is_not_excluded(self):
        self._check(_bar(99.5, 70.0, 100.5, 84.0), False)

    def test_marker_near_edge_but_31_degrees_off_pole_is_not_excluded(self):
        self._check(_bar(99.5, 108.0, 100.5, 126.0, angle=59.0), False)

    def test_marker_near_edge_29_degrees_off_pole_is_excluded(self):
        self._check(_bar(99.5, 108.0, 100.5, 126.0, angle=61.0), True)

    def test_marker_near_edge_perpendicular_to_pole_is_not_excluded(self):
        self._check(_bar(99.5, 108.0, 100.5, 126.0, angle=0.0), False)

    def test_singapore_far_collinear_marker_is_not_excluded(self):
        self._check(_far_bar(), False)

    def test_two_markers_meeting_criterion_are_both_excluded_in_pool_order(self):
        first = _sf_bar(y0=108.0, y1=122.0)
        second = _bar(102.5, 110.0, 103.5, 124.0)
        point, source, excluded = _resolve([first, _far_bar(), second])
        self.assertEqual(source, "computed")
        self.assertAlmostEqual(point[0], P[0], places=6)
        self.assertEqual(_ids(excluded), [id(first), id(second)])

    def test_only_markers_meeting_criterion_are_excluded_among_mixed_pool(self):
        sf = _sf_bar()
        pool = [_s1_bar(), sf, _far_bar(), _s2_bar(), _t_bar()]
        point, source, excluded = _resolve(pool)
        self.assertEqual(source, "computed")
        self.assertAlmostEqual(point[1], P[1], places=6)
        self.assertEqual(_ids(excluded), [id(sf)])


class ExtractMarkersEndToEnd(unittest.TestCase):
    def test_singapore_shaped_state_cuts_at_p_computed(self):
        pool = [_s1_bar(), _s2_bar(), _far_bar()]
        out, _elements = _run_extract(pool)
        control = out["trackObject"]["trackMarkers"]["controlLine"]
        self.assertEqual(control["source"], "computed")
        self.assertAlmostEqual(control["position"]["x"], P[0], places=6)
        self.assertAlmostEqual(control["position"]["y"], P[1], places=6)

    def test_singapore_far_marker_stays_in_pool_and_becomes_speed_trap(self):
        far = _far_bar()
        pool = [_s1_bar(), _s2_bar(), far]
        out, elements = _run_extract(pool)
        markers = out["trackObject"]["trackMarkers"]
        self.assertIsNotNone(markers["T"])
        self.assertEqual(_xy(markers["T"]["position"]), far.centroid)
        self.assertNotIn("controlLine", out["trackObject"].get("trackMarkerAmbiguity", {}))

    def test_genuine_sf_bar_excluded_and_speed_trap_still_resolved(self):
        sf, s1, s2, t = _sf_bar(), _s1_bar(), _s2_bar(), _t_bar()
        out, elements = _run_extract([sf, s1, s2, t])
        markers = out["trackObject"]["trackMarkers"]
        self.assertIsNotNone(markers["T"])
        self.assertEqual(_xy(markers["T"]["position"]), t.centroid)
        self.assertEqual(_xy(markers["S1"]["position"]), s1.centroid)
        self.assertEqual(_xy(markers["S2"]["position"]), s2.centroid)
        self.assertNotIn("trackMarkerAmbiguity", out["trackObject"])

    def test_genuine_sf_bar_triangles_leave_elements(self):
        sf, s1, s2, t = _sf_bar(), _s1_bar(), _s2_bar(), _t_bar()
        out, elements = _run_extract([sf, s1, s2, t])
        remaining = {id(o) for o in out["elementsObject"]}
        for tri in sf.tris:
            obj = next(o for o in elements if tuple(o["pts"]) == tuple(tri))
            self.assertNotIn(id(obj), remaining)
        self.assertEqual(len(out["elementsObject"]), 0)

    def test_genuine_sf_bar_is_not_assigned_s1_even_when_closest_to_s1_target(self):
        sf, s1, s2, t = _sf_bar(), _s1_bar(), _s2_bar(), _t_bar()
        out, _elements = _run_extract([sf, s1, s2, t], s1=3.0, s2=317.0, s3=640.0)
        markers = out["trackObject"]["trackMarkers"]
        for role in ("S1", "S2", "T"):
            entry = markers[role]
            if entry is not None:
                self.assertNotEqual(_xy(entry["position"]), sf.centroid)
        self.assertAlmostEqual(markers["controlLine"]["position"]["y"], P[1], places=6)
        self.assertEqual(markers["controlLine"]["source"], "computed")

    def test_genuine_sf_bar_cut_stays_at_p_not_marker_centroid(self):
        sf, s1, s2, t = _sf_bar(), _s1_bar(), _s2_bar(), _t_bar()
        out, _elements = _run_extract([sf, s1, s2, t])
        control = out["trackObject"]["trackMarkers"]["controlLine"]
        self.assertEqual(control["source"], "computed")
        self.assertAlmostEqual(control["position"]["x"], P[0], places=6)
        self.assertAlmostEqual(control["position"]["y"], P[1], places=6)

    def test_two_markers_meeting_criterion_both_removed_and_reported(self):
        first = _sf_bar(y0=108.0, y1=122.0)
        second = _bar(102.5, 110.0, 103.5, 124.0)
        s1, s2, t = _s1_bar(), _s2_bar(), _t_bar()
        out, elements = _run_extract([first, second, s1, s2, t])
        track_object = out["trackObject"]
        markers = track_object["trackMarkers"]
        self.assertEqual(markers["controlLine"]["source"], "computed")
        self.assertAlmostEqual(markers["controlLine"]["position"]["y"], P[1], places=6)
        reported = track_object["trackMarkerAmbiguity"]["controlLine"]
        self.assertEqual([_xy(r["centroid"]) for r in reported],
                         [first.centroid, second.centroid])
        self.assertIsNotNone(markers["T"])
        self.assertEqual(_xy(markers["T"]["position"]), t.centroid)
        self.assertEqual(len(out["elementsObject"]), 0)

    def test_no_marker_meeting_criterion_leaves_pool_unchanged(self):
        s1, s2, t1, t2 = _s1_bar(), _s2_bar(), _t_bar(), _bar(159.5, 293.0, 160.5, 307.0)
        out, _elements = _run_extract([s1, s2, t1, t2])
        track_object = out["trackObject"]
        self.assertEqual(len(track_object["trackMarkerAmbiguity"]["T"]), 2)
        self.assertNotIn("controlLine", track_object["trackMarkerAmbiguity"])
        self.assertEqual(track_object["trackMarkers"]["controlLine"]["source"], "computed")
        self.assertEqual(len(out["elementsObject"]), 4)


if __name__ == "__main__":
    unittest.main()
