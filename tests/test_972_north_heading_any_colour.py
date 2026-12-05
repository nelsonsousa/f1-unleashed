import unittest

import numpy as np

from app.services.page_extractor import Page, extract_north_heading

PURPLE = (0.625, 0.496, 1.0)
BLACK = (0.0, 0.0, 0.0)
GREY = (0.328, 0.328, 0.328)
ORANGE = (1.0, 0.5, 0.0)


def path(pts, fill=None, stroke=None):
    arr = np.array(pts, dtype=float)
    return {"fill": fill, "stroke": stroke, "pts": arr,
            "bbox": (arr[:, 0].min(), arr[:, 1].min(), arr[:, 0].max(), arr[:, 1].max())}


def disc():
    return path([(90, 90), (110, 90), (110, 110), (90, 110)], fill=PURPLE)


def north_spike(fill=BLACK, stroke=None):
    return path([(97, 105), (103, 105), (100, 130)], fill=fill, stroke=stroke)


def page(*paths):
    return Page(index=1, mediabox=[0, 0, 595, 842], paths=list(paths), chars=[])


class ExtractNorthHeadingTests(unittest.TestCase):
    def test_black_spike_identified(self):
        r = extract_north_heading(page(disc(), north_spike(BLACK)))
        self.assertEqual(r["status"], "identified")
        self.assertEqual(r["north_heading_deg"], 0)
        self.assertEqual(r["north_tick_tip_pdf_xy"], [100.0, 130.0])

    def test_black_stroke_only_spike_identified(self):
        r = extract_north_heading(page(disc(), north_spike(fill=None, stroke=BLACK)))
        self.assertEqual(r["status"], "identified")
        self.assertEqual(r["north_heading_deg"], 0)

    def test_dark_grey_spike_identified(self):
        r = extract_north_heading(page(disc(), north_spike(GREY)))
        self.assertEqual(r["status"], "identified")
        self.assertEqual(r["north_heading_deg"], 0)

    def test_coloured_spike_identified(self):
        r = extract_north_heading(page(disc(), north_spike(ORANGE)))
        self.assertEqual(r["status"], "identified")
        self.assertEqual(r["north_heading_deg"], 0)

    def test_rotated_grey_spike_bearing(self):
        spike = path([(105, 97), (105, 103), (130, 100)], fill=GREY)
        r = extract_north_heading(page(disc(), spike))
        self.assertEqual(r["north_heading_deg"], 90)

    def test_spike_outside_band_ignored(self):
        far = path([(197, 105), (203, 105), (200, 130)], fill=BLACK)
        near = path([(100, 98), (102, 98), (101, 104)], fill=GREY)
        r = extract_north_heading(page(disc(), far, near))
        self.assertEqual(r["status"], "not identified")
        self.assertIn("no tick mark in the", r["reason"])

    def test_no_disc_not_identified(self):
        r = extract_north_heading(page(north_spike(BLACK)))
        self.assertEqual(r["status"], "not identified")
        self.assertEqual(
            r["reason"],
            f"no fill colour matching the compass convention {(0.625, 0.496, 1.0)}")

    def test_stray_path_in_band_is_accepted_by_human_decision(self):
        stray = path([(97, 75), (103, 75), (100, 55)], fill=ORANGE)
        r = extract_north_heading(page(disc(), north_spike(BLACK), stray))
        self.assertEqual(r["status"], "identified")
        self.assertEqual(r["north_heading_deg"], 180)


if __name__ == "__main__":
    unittest.main()
