import unittest

from app.services.trackmap_pure.extract_icons import extract_icons

START = [
    [(473.7, 264.02), (473.7, 262.64), (479.16, 264.02)],
    [(473.7, 262.64), (479.16, 264.02), (479.16, 262.64)],
    [(476.4, 265.4), (480.54, 264.02), (472.32, 264.02)],
]
CONTROL = [
    [(0.0, 0.0), (0.0, 1.0), (1.0, 0.0)],
    [(1.0, 1.0), (0.0, 1.0), (1.0, 0.0)],
    [(1.0, 0.0), (1.0, 1.0), (2.0, 0.0)],
    [(2.0, 1.0), (1.0, 1.0), (2.0, 0.0)],
]


def tri(pts, colour, scale=1.0, dx=0.0, dy=0.0):
    return {"pts": [(x * scale + dx, y * scale + dy) for x, y in pts], "fill": True,
            "stroke": False, "non_stroking_color": colour}


def state(arrow_colour):
    legend = {"startLine": {"objects": [tri(t, 0.0) for t in START]},
              "controlLine": {"objects": [tri(t, 0.0) for t in CONTROL]}}
    elements = [tri(t, 0.0, 6.0, 80.0, 200.0) for t in CONTROL]
    elements += [tri(t, arrow_colour, 2.1, -900.0, -300.0) for t in START]
    for k, (w, h) in enumerate(((9.0, 2.0), (3.0, 7.0))):
        x, y = 300.0 + 40.0 * k, 100.0
        elements.append(tri([(0.0, 0.0), (w, 0.0), (0.0, h)], 0.0, 1.0, x, y))
        elements.append(tri([(w, h), (w, 0.0), (0.0, h)], 0.0, 1.0, x, y))
    return {"trackObject": {"legend": legend}, "elementsObject": elements}


class GreyStartArrow(unittest.TestCase):
    def test_black_arrow_matches(self):
        out = extract_icons(state(0.0))
        self.assertEqual(len(out["trackObject"]["startLineIcon"]["triangles"]), 3)

    def test_dark_grey_arrow_matches(self):
        out = extract_icons(state(0.328))
        self.assertEqual(len(out["trackObject"]["startLineIcon"]["triangles"]), 3)
        self.assertEqual(len(out["trackObject"]["controlLineIcon"]["triangles"]), 4)
