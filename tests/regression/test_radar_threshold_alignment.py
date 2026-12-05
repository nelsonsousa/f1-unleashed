import numpy as np

from app.services import weather_contours as wc

GEO = {"circuit_frac_x": 0.5, "circuit_frac_y": 0.5, "width_m": 35000.0}


def _grid(value):
    z = np.full((9, 9), -32, dtype=int)
    z[4, 4] = value
    return z


def test_rain_alert_starts_just_above_the_empty_tile_floor():
    floor = wc.BANDS[0][1]
    assert wc.rain_alert(_grid(floor + 1), GEO)["rain"] is True
    assert wc.rain_alert(_grid(floor), GEO)["rain"] is False


def test_an_empty_tile_raises_no_alert():
    empty = np.full((9, 9), wc.BANDS[0][1], dtype=int)
    assert wc.rain_alert(empty, GEO) == {"rain": False}
