import math
import re
import unittest

from app.services import weather_contours as wc


class RainTintTests(unittest.TestCase):

    def test_drop_fill_is_steel_grey(self):
        self.assertEqual(wc.RAIN_DROP_FILL, "#a7b6c2")

    def test_drop_stroke_is_steel_grey(self):
        self.assertEqual(wc.RAIN_DROP_STROKE, "#7c8994")

    def test_tint_is_not_the_old_ink_blue(self):
        self.assertNotEqual(wc.RAIN_DROP_FILL, "#dbe9ff")
        self.assertNotEqual(wc.RAIN_DROP_STROKE, "#5b7ea6")




class OrganicTileTests(unittest.TestCase):









    def test_seeded_rng_is_deterministic_and_bounded(self):
        rng = wc._seeded_rng(12345)
        values = [rng() for _ in range(50)]
        rng2 = wc._seeded_rng(12345)
        values2 = [rng2() for _ in range(50)]
        self.assertEqual(values, values2)
        for v in values:
            self.assertGreaterEqual(v, 0.0)
            self.assertLess(v, 1.0)




def _minimal_payload() -> dict:
    return {
        "geometry": {
            "width_m": 51200.0,
            "circuit_frac_x": 0.5,
            "circuit_frac_y": 0.5,
            "zoom": 12,
            "tiles": 4,
        },
        "bands": [
            {
                "name": "mist",
                "level": -19,
                "polygons": [[[[0.0, 0.0], [10.0, 0.0], [10.0, 10.0]]]],
            }
        ],
        "alert": {"rain": False},
    }


if __name__ == "__main__":
    unittest.main()
