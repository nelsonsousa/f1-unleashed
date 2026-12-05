import json
import math
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app.services.trackmap import straight_mode_zone_extractor as sme

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
NORMAL = [1.0, 0.0, 0.0]
LOW = [0.0, 0.496, 1.0]


def _load(name):
    return json.loads((FIXTURES / name).read_text())


def _curves(triangles, colour):
    curves = []
    for tri in triangles:
        pts = [tuple(p) for p in tri]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        curves.append({"type": "LTCurve", "fill": True, "pts": pts,
                       "non_stroking_color": colour,
                       "bbox": (min(xs), min(ys), max(xs), max(ys))})
    return curves


def _run(fixture, label_arc_index):
    data = _load(fixture)
    centerline = [tuple(p) for p in data["centerline"]]
    curves = _curves(data["normal"], NORMAL) + _curves(data["low"], LOW)
    mid = centerline[label_arc_index]
    label = ("2", {"text": "2", "bbox": (mid[0], mid[1], mid[0], mid[1]), "members": []})
    colours = {"normal_grip_colour": NORMAL, "low_grip_colour": LOW,
               "normal_grip_zone_count": 1, "low_grip_zone_count": 1}
    targets = {
        "find_legend": mock.Mock(return_value=(None, [], [])),
        "extract_straight_mode_zones": mock.Mock(return_value=colours),
        "_legend_exclusion_bbox": mock.Mock(return_value=None),
        "find_circuit_data_panel_bbox": mock.Mock(return_value=None),
        "extract_black_triangle_family": mock.Mock(return_value=[]),
        "extract_v4_from_black_triangles": mock.Mock(
            return_value=SimpleNamespace(even_centerline=centerline, odd_centerline=None)),
        "_sm_label_char_pool": mock.Mock(return_value=[]),
        "_resolve_blue_rail_labels": mock.Mock(return_value=[label]),
        "_resolve_control_line_via_pole": mock.Mock(
            return_value=SimpleNamespace(resolved=False, resolved_position=None)),
    }
    patches = [mock.patch.object(sme, name, value) for name, value in targets.items()]
    for p in patches:
        p.start()
    try:
        result = sme.extract_straight_mode_zones_geometry([], curves, "test")
    finally:
        for p in patches:
            p.stop()
    return data, centerline, result


def _centroid(tri):
    return (sum(p[0] for p in tri) / 3, sum(p[1] for p in tri) / 3)


def _far_end(centerline, triangles, start):
    cum = sme._cumulative_arc_lengths(centerline)
    best = None
    for tri in triangles:
        proj = sme._project_to_centerline(centerline, cum, _centroid(tri))
        d = math.hypot(proj.point[0] - start[0], proj.point[1] - start[1])
        if best is None or d > best[0]:
            best = (d, proj.point)
    return best[1]


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


class SepangFragmentedRailsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.centerline, cls.result = _run("sepang_sm_zone2_fragments.json", 60)

    def test_normal_grip_fragments_resolve_to_one_zone(self):
        zones = self.result.red_zones
        self.assertEqual(len(zones), 1)
        zone = zones[0]
        self.assertTrue(zone.start_resolved)
        self.assertEqual(len(zone.rails), 1)
        self.assertGreater(zone.rails[0].n_triangles, 100)

    def test_normal_grip_zone_ends_at_last_fragment(self):
        zone = self.result.red_zones[0]
        self.assertIsNotNone(zone.start_point)
        end = _far_end(self.centerline, self.data["normal"], zone.start_point)
        self.assertLess(_dist(zone.end_point, end), 0.25)

    def test_low_grip_fragments_resolve_to_one_paired_zone(self):
        zones = self.result.blue_zones
        self.assertEqual(len(zones), 1)
        zone = zones[0]
        self.assertTrue(zone.start_resolved)
        self.assertEqual(len(zone.rails), 2)
        for rail in zone.rails:
            self.assertGreater(rail.n_triangles, 100)
        self.assertEqual(self.result.blue_unpaired, [])

    def test_low_grip_zone_ends_at_last_fragment(self):
        zone = self.result.blue_zones[0]
        self.assertIsNotNone(zone.start_point)
        end = _far_end(self.centerline, self.data["low"], zone.start_point)
        self.assertLess(_dist(zone.end_point, end), 0.25)


class ContiguousRailsUnchangedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.centerline, cls.result = _run("zandvoort_sm_zone1_rails.json", 40)

    def test_single_chain_normal_rail_is_left_as_one_zone(self):
        zones = self.result.red_zones
        self.assertEqual(len(zones), 1)
        self.assertTrue(zones[0].start_resolved)
        self.assertEqual(zones[0].rails[0].n_triangles, 74)

    def test_single_chain_low_rails_are_left_as_one_pair(self):
        zones = self.result.blue_zones
        self.assertEqual(len(zones), 1)
        self.assertEqual(sorted(r.n_triangles for r in zones[0].rails), [60, 62])

    def test_zone_end_points_match_far_rail_end(self):
        zone = self.result.red_zones[0]
        self.assertIsNotNone(zone.start_point)
        end = _far_end(self.centerline, self.data["normal"], zone.start_point)
        self.assertLess(_dist(zone.end_point, end), 0.25)


if __name__ == "__main__":
    unittest.main()
