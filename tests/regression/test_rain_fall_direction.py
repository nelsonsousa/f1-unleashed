import math
import re

import pytest

from tests.regression import test_radar_rotation_scale as base

_TO = re.compile(r'<animateTransform[^>]*from="0,0" to="(-?[\d.]+),(-?[\d.]+)" dur="(\d+)ms"')
_ROT = re.compile(r"rotate\((-?\d+)\) scale")
MAX_AXIS_ERROR_DEG = 12.0


def _render(wind_from, heading):
    payload = base._payload(base._north_ring(), dbz=-5, wind=wind_from)
    return base._render_direct(payload, heading, clip=(0, 0, 6000, 6000))


def _motion_and_axis(svg):
    tx, ty, dur = _TO.search(svg).groups()
    rot = math.radians(int(_ROT.search(svg).group(1)))
    axis = (-math.sin(rot), math.cos(rot))
    return (float(tx), float(ty)), axis, int(dur)


def _angle_between(u, v):
    cos = (u[0] * v[0] + u[1] * v[1]) / (math.hypot(*u) * math.hypot(*v))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


@pytest.mark.parametrize("wind_from", [0, 45, 90, 135, 180, 225, 270, 315])
@pytest.mark.parametrize("heading", [0.0, 3.0, 90.0])
def test_rain_moves_along_the_streak_axis(wind_from, heading):
    motion, axis, _ = _motion_and_axis(_render(wind_from, heading))
    assert _angle_between(motion, axis) <= MAX_AXIS_ERROR_DEG


@pytest.mark.parametrize("wind_from", [90, 270, 45])
def test_rain_speed_is_the_same_whatever_the_direction(wind_from):
    svg = _render(wind_from, 3.0)
    (tx, ty), _, dur = _motion_and_axis(svg)
    ref_svg = _render(180, 0.0)
    (rx, ry), _, ref_dur = _motion_and_axis(ref_svg)
    assert math.hypot(tx, ty) / dur == pytest.approx(math.hypot(rx, ry) / ref_dur, rel=1e-3)
