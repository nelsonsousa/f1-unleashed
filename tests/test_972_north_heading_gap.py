import unittest

import numpy as np

from app.services.page_extractor import Page, extract_north_heading

PURPLE = (0.625, 0.496, 1.0)
GREY = (0.328, 0.328, 0.328)
ORANGE = (1.0, 0.5, 0.0)
CX, CY, R = 100.0, 100.0, 10.0


def path(pts, fill=None, stroke=None):
    arr = np.array(pts, dtype=float)
    return {"fill": fill, "stroke": stroke, "pts": arr,
            "bbox": (arr[:, 0].min(), arr[:, 1].min(), arr[:, 0].max(), arr[:, 1].max())}


def disc(fill=PURPLE):
    return path([(CX - R, CY - R), (CX + R, CY - R), (CX + R, CY + R), (CX - R, CY + R)],
                fill=fill)


def blip(dist, fill=GREY, stroke=None):
    """Blip."""
    y = CY + dist
    return path([(CX - 0.5, y - 0.5), (CX + 0.5, y - 0.5), (CX, y + 0.5)], fill=fill, stroke=stroke)


def page(*paths):
    return Page(index=1, mediabox=[0, 0, 595, 842], paths=list(paths), chars=[])


class BandBoundaries(unittest.TestCase):
    def test_path_exactly_at_inner_band_edge_is_accepted(self):
        r = extract_north_heading(page(disc(), blip(1.6 * R)))
        self.assertEqual(r["status"], "identified")
        self.assertEqual(r["north_heading_deg"], 0)

    def test_path_exactly_at_outer_band_edge_is_accepted(self):
        r = extract_north_heading(page(disc(), blip(4.0 * R)))
        self.assertEqual(r["status"], "identified")

    def test_path_just_inside_inner_edge_is_ignored(self):
        r = extract_north_heading(page(disc(), blip(1.6 * R - 0.5)))
        self.assertEqual(r["status"], "not identified")

    def test_path_just_outside_outer_edge_is_ignored(self):
        r = extract_north_heading(page(disc(), blip(4.0 * R + 0.5)))
        self.assertEqual(r["status"], "not identified")


class ColourIndependence(unittest.TestCase):
    def test_coloured_stroke_only_spike_is_identified(self):
        r = extract_north_heading(page(disc(), blip(25, fill=None, stroke=ORANGE)))
        self.assertEqual(r["status"], "identified")
        self.assertEqual(r["north_heading_deg"], 0)

    def test_each_colour_gives_the_same_bearing(self):
        for colour in [(0.0, 0.0, 0.0), GREY, ORANGE, (1.0, 1.0, 1.0), (0.1, 0.9, 0.2)]:
            with self.subTest(colour=colour):
                r = extract_north_heading(page(disc(), blip(25, fill=colour)))
                self.assertEqual(r["north_heading_deg"], 0)

    def test_nearer_stray_does_not_override_the_farthest_point(self):
        r = extract_north_heading(page(disc(), blip(25), blip(-18, fill=ORANGE)))
        self.assertEqual(r["north_heading_deg"], 0)


class DiscHandling(unittest.TestCase):
    def test_disc_alone_is_not_a_tick_candidate(self):
        r = extract_north_heading(page(disc()))
        self.assertEqual(r["status"], "not identified")
        self.assertIn("no tick mark in the", r["reason"])

    def test_disc_split_into_two_purple_paths_is_still_excluded(self):
        left = path([(CX - R, CY - R), (CX, CY - R), (CX, CY + R), (CX - R, CY + R)], fill=PURPLE)
        right = path([(CX, CY - R), (CX + R, CY - R), (CX + R, CY + R), (CX, CY + R)], fill=PURPLE)
        r = extract_north_heading(page(left, right))
        self.assertEqual(r["status"], "not identified")
        self.assertIn("no tick mark in the", r["reason"])

    def test_zero_extent_disc_is_not_identified(self):
        dot = path([(CX, CY), (CX, CY)], fill=PURPLE)
        r = extract_north_heading(page(dot, blip(25)))
        self.assertEqual(r["status"], "not identified")
        self.assertEqual(r["reason"], "compass disc has zero extent")

    def test_disc_colour_within_tolerance_is_recognised(self):
        r = extract_north_heading(page(disc(fill=(0.629, 0.496, 1.0)), blip(25)))
        self.assertEqual(r["status"], "identified")

    def test_disc_colour_outside_tolerance_is_not_a_disc(self):
        r = extract_north_heading(page(disc(fill=(0.7, 0.496, 1.0)), blip(25)))
        self.assertEqual(r["status"], "not identified")
        self.assertIn("compass convention", r["reason"])


class LogCallback(unittest.TestCase):
    def test_log_callback_receives_heading_message(self):
        seen = []
        r = extract_north_heading(page(disc(), blip(25)), log=seen.append)
        self.assertEqual(r["status"], "identified")
        self.assertEqual(len(seen), 1)
        self.assertIn("north heading", seen[0])
        self.assertIn("bearing 0.0 deg", seen[0])


if __name__ == "__main__":
    unittest.main()
