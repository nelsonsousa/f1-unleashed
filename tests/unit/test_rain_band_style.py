import pytest

from app.services import weather_contours as wc
from app.services.weather_contours import BAND_STYLE


def _density(name):
    s = BAND_STYLE[name]
    return s["density"] / (s["tile"] ** 2)


def _speed(name):
    return BAND_STYLE[name]["tile"] / BAND_STYLE[name]["fall_ms"] * 1000


@pytest.mark.parametrize("name,tile", [("trace", 240.0), ("mist", 240.0), ("light", 200.0),
                                       ("moderate", 160.0), ("heavy", 125.0), ("very-heavy", 100.0)])
def test_tile_sizes(name, tile):
    assert BAND_STYLE[name]["tile"] == tile


def test_trace_drops_are_as_wide_as_mist_drops():
    assert (BAND_STYLE["trace"]["drop_w"], BAND_STYLE["trace"]["drop_h"]) == (0.6, 10.0)


def test_heavy_speed_is_125_units_per_second():
    assert _speed("heavy") == pytest.approx(125.0)


def test_very_heavy_keeps_the_former_heavy_drop_and_timing():
    s = BAND_STYLE["very-heavy"]
    assert (s["drop_w"], s["drop_h"], s["density"], s["fall_ms"]) == (0.8, 14.0, 24, 800)


def test_heavy_density_is_about_halfway_between_moderate_and_very_heavy():
    assert _density("heavy") == pytest.approx((_density("moderate") + _density("very-heavy")) / 2, rel=0.1)


def test_drop_size_multiplier_is_one_and_a_half():
    assert wc.RAIN_DROP_SIZE == 1.5
