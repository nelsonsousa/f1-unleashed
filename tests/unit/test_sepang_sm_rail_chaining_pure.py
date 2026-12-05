import unittest
from unittest import mock

from app.services.trackmap_pure import extract_straight_mode_zones as pure
from tests.unit.test_sepang_sm_rail_chaining import (
    LOW,
    NORMAL,
    _curves,
    _dist,
    _far_end,
    _load,
)


def _run(fixture):
    data = _load(fixture)
    centerline = data["centerline"]
    elements = _curves(data["normal"], NORMAL) + _curves(data["low"], LOW)
    state = {
        "trackObject": {
            "legend": {"straightMode": {"normalGrip": {"colour": NORMAL},
                                        "lowGrip": {"colour": LOW}}},
            "centerline": {"points": [{"x": p[0], "y": p[1]} for p in centerline]},
            "trackData": {"trackLength": 1000.0,
                          "straightMode": {"normalGrip": [{"n": 1}], "lowGrip": [{"n": 1}]}},
        },
        "elementsObject": elements,
    }
    claimed = [{"centroid": (0.0, 0.0), "parent": {}}]
    with mock.patch.object(pure, "_walk_label_chain", mock.Mock(return_value=("2", claimed))), \
            mock.patch.object(pure, "_sm_label_char_pool", mock.Mock(return_value=[])):
        out = pure.extract_straight_mode_zones(state)
    return data, [tuple(p) for p in centerline], out["trackObject"]["straightModeZones"]


def _pt(d):
    return (d["x"], d["y"])


class SepangPipelineFragmentedRailsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.centerline, cls.zones = _run("sepang_sm_zone2_fragments.json")

    def test_normal_grip_resolves_to_one_single_rail_zone(self):
        zones = self.zones["normalGrip"]
        self.assertEqual(len(zones), 1)
        self.assertTrue(zones[0]["resolved"])
        self.assertEqual(zones[0]["railCount"], 1)

    def test_normal_grip_zone_ends_at_last_fragment(self):
        zone = self.zones["normalGrip"][0]
        self.assertIsNotNone(zone["startPoint"])
        end = _far_end(self.centerline, self.data["normal"], _pt(zone["startPoint"]))
        self.assertLess(_dist(_pt(zone["endPoint"]), end), 0.25)

    def test_low_grip_resolves_to_one_paired_zone(self):
        zones = self.zones["lowGrip"]
        self.assertEqual(len(zones), 1)
        self.assertTrue(zones[0]["resolved"])
        self.assertEqual(zones[0]["railCount"], 2)
        self.assertEqual(self.zones["unresolvedRails"], [])

    def test_low_grip_zone_ends_at_last_fragment(self):
        zone = self.zones["lowGrip"][0]
        self.assertIsNotNone(zone["startPoint"])
        end = _far_end(self.centerline, self.data["low"], _pt(zone["startPoint"]))
        self.assertLess(_dist(_pt(zone["endPoint"]), end), 0.25)


class ZandvoortPipelineUnchangedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.centerline, cls.zones = _run("zandvoort_sm_zone1_rails.json")

    def test_single_chain_rails_resolve_as_before(self):
        normal = self.zones["normalGrip"]
        low = self.zones["lowGrip"]
        self.assertEqual([(z["number"], z["resolved"], z["railCount"]) for z in normal],
                         [(2, True, 1)])
        self.assertEqual([(z["number"], z["resolved"], z["railCount"]) for z in low],
                         [(2, True, 2)])

    def test_zone_end_point_is_far_rail_end(self):
        zone = self.zones["normalGrip"][0]
        end = _far_end(self.centerline, self.data["normal"], _pt(zone["startPoint"]))
        self.assertLess(_dist(_pt(zone["endPoint"]), end), 0.25)


if __name__ == "__main__":
    unittest.main()
