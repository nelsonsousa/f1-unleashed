import unittest

from app.services.trackmap.track_marker_extractor import _find_corroborating_black_marker
from app.services.trackmap_pure import extract_markers as em
from tests.regression.test_JYqlwofw_control_line_sf_resolution import (
    EDGE, P, _bar, _centerline_points, _far_bar, _ids, _resolve, _run_extract, _s1_bar,
    _s2_bar, _sf_bar, _t_bar, _track_object, _xy)


class StrictBoundariesAtExactlyFive(unittest.TestCase):
    def test_marker_5_001_pt_perpendicular_from_pole_line_is_not_excluded(self):
        bar = _bar(104.501, 108.0, 105.501, 126.0)
        self.assertEqual(_ids(_resolve([bar])[2]), [])

    def test_marker_exactly_5_pt_from_edge_along_pole_is_not_excluded(self):
        bar = _bar(99.5, EDGE[1] - 5.0 - 14.0, 100.5, EDGE[1] - 5.0)
        self.assertEqual(_ids(_resolve([bar])[2]), [])

    def test_marker_exactly_30_degrees_off_pole_is_excluded(self):
        bar = _bar(99.5, 108.0, 100.5, 126.0, angle=120.0)
        self.assertEqual(_ids(_resolve([bar])[2]), [id(bar)])


class AngleFolding(unittest.TestCase):
    def test_reversed_long_axis_angles_are_treated_as_collinear(self):
        for angle in (270.0, -90.0, 91.0, 89.0):
            with self.subTest(angle=angle):
                bar = _bar(99.5, 108.0, 100.5, 126.0, angle=angle)
                self.assertEqual(_ids(_resolve([bar])[2]), [id(bar)])

    def test_angle_just_over_tolerance_after_folding_is_not_excluded(self):
        bar = _bar(99.5, 108.0, 100.5, 126.0, angle=-59.5)
        self.assertEqual(_ids(_resolve([bar])[2]), [])


class CutIsAlwaysPWhereverTheMarkerSits(unittest.TestCase):
    def test_marker_swept_along_the_pole_line_never_moves_the_cut(self):
        for y in (-300.0, -50.0, 0.0, 60.0, 100.0, 108.0, 120.0, 140.0, 250.0, 290.0):
            bar = _bar(99.5, y, 100.5, y + 14.0)
            with self.subTest(y=y):
                point, source, _excluded = _resolve([bar, _s1_bar(), _s2_bar()])
                self.assertEqual(source, "computed")
                self.assertAlmostEqual(point[0], P[0], places=6)
                self.assertAlmostEqual(point[1], P[1], places=6)

    def test_corroborating_marker_exclusion_depends_only_on_the_edge_not_on_p(self):
        near_p_only = _bar(99.5, 119.0, 100.5, 133.0)
        point, source, excluded = _resolve([near_p_only])
        self.assertEqual(source, "computed")
        self.assertEqual(_ids(excluded), [id(near_p_only)] if
                         em._point_to_bbox_distance(EDGE, near_p_only.bbox) < 5.0 else [])


class PointToBboxDistance(unittest.TestCase):
    def test_point_inside_bbox_is_zero(self):
        self.assertEqual(em._point_to_bbox_distance((5.0, 5.0), (0.0, 0.0, 10.0, 10.0)), 0.0)

    def test_point_on_bbox_boundary_is_zero(self):
        self.assertEqual(em._point_to_bbox_distance((10.0, 3.0), (0.0, 0.0, 10.0, 10.0)), 0.0)

    def test_point_beside_bbox_is_axis_distance(self):
        self.assertEqual(em._point_to_bbox_distance((13.0, 5.0), (0.0, 0.0, 10.0, 10.0)), 3.0)
        self.assertEqual(em._point_to_bbox_distance((5.0, -4.0), (0.0, 0.0, 10.0, 10.0)), 4.0)

    def test_point_diagonal_to_corner_is_euclidean(self):
        self.assertEqual(em._point_to_bbox_distance((13.0, 14.0), (0.0, 0.0, 10.0, 10.0)), 5.0)
        self.assertEqual(em._point_to_bbox_distance((-3.0, -4.0), (0.0, 0.0, 10.0, 10.0)), 5.0)


class MissingInputsStillRaise(unittest.TestCase):
    def test_missing_control_line_icon_raises_value_error(self):
        track_object = _track_object()
        del track_object["controlLineIcon"]
        with self.assertRaises(ValueError):
            em._resolve_control_line(track_object, [], _centerline_points(), [])

    def test_missing_control_line_position_raises_value_error(self):
        track_object = _track_object()
        del track_object["controlLinePosition"]
        with self.assertRaises(ValueError):
            em._resolve_control_line(track_object, [], _centerline_points(), [])


class ExtractMarkersReporting(unittest.TestCase):
    def test_three_qualifying_markers_are_all_removed_and_reported_in_pool_order(self):
        a = _sf_bar(y0=108.0, y1=122.0)
        b = _bar(102.5, 110.0, 103.5, 124.0)
        c = _bar(97.0, 110.0, 98.0, 124.0)
        out, _ = _run_extract([a, b, c, _s1_bar(), _s2_bar(), _t_bar()])
        reported = out["trackObject"]["trackMarkerAmbiguity"]["controlLine"]
        self.assertEqual([_xy(r["centroid"]) for r in reported],
                         [a.centroid, b.centroid, c.centroid])
        self.assertEqual(out["trackObject"]["trackMarkers"]["controlLine"]["source"], "computed")

    def test_controlline_and_t_ambiguity_are_both_reported_together(self):
        a = _sf_bar(y0=108.0, y1=122.0)
        b = _bar(102.5, 110.0, 103.5, 124.0)
        t1, t2 = _t_bar(), _bar(159.5, 293.0, 160.5, 307.0)
        out, _ = _run_extract([a, b, _s1_bar(), _s2_bar(), t1, t2])
        amb = out["trackObject"]["trackMarkerAmbiguity"]
        self.assertEqual(len(amb["controlLine"]), 2)
        self.assertEqual(len(amb["T"]), 2)

    def test_no_ambiguity_key_when_nothing_is_ambiguous(self):
        out, _ = _run_extract([_sf_bar(), _s1_bar(), _s2_bar(), _t_bar()])
        self.assertNotIn("trackMarkerAmbiguity", out["trackObject"])

    def test_singapore_far_marker_is_not_in_ambiguity_report(self):
        out, _ = _run_extract([_far_bar(), _s1_bar(), _s2_bar()])
        self.assertNotIn("controlLine", out["trackObject"].get("trackMarkerAmbiguity", {}))


class OldPipelineUnaffected(unittest.TestCase):
    def test_shared_corroboration_helper_still_accepts_the_far_collinear_marker(self):
        far = _far_bar()
        self.assertIs(_find_corroborating_black_marker([far], (100.0, 96.0), 90.0), far)


if __name__ == "__main__":
    unittest.main()
