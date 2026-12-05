import json
import math
import re
from pathlib import Path
from unittest import mock

import pytest

from tests.regression import test_radar_rotation_scale as base

SIDE = 1500.0
_ROT_GROUP = re.compile(r'<g clip-path="url\(#rainclip-[a-z-]+\)"><g transform="rotate\((-?[\d.]+)[ ,]+(-?[\d.]+)[ ,]+(-?[\d.]+)\)">')
_TO = re.compile(r'<animateTransform[^>]*from="0,0" to="(-?[\d.]+),(-?[\d.]+)"')


def _event(root, rotation, flip):
    event = Path(root) / "event"
    session = event / "Race"
    session.mkdir(parents=True, exist_ok=True)
    sy = -1 if flip else 1
    (event / "trackMap.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 6000 6000">'
        f'<g class="track" transform="translate(0,0) scale(1,{sy}) rotate({rotation})">'
        '<path d="M2900,2900 L3100,3100"/>'
        f'<g class="start-finish" transform="translate({base.PIVOT[0]:g},{base.PIVOT[1]:g})"/>'
        '</g></svg>')
    theta = math.radians(rotation)
    cx = base.PIVOT[0] * math.cos(theta) - base.PIVOT[1] * math.sin(theta)
    cy = sy * (base.PIVOT[0] * math.sin(theta) + base.PIVOT[1] * math.cos(theta))
    half = SIDE / 2.0
    (event / "trackMetadata.json").write_text(json.dumps({
        "svg_to_meters": 1.0, "rotation_deg": rotation, "north_heading_deg": 0.0,
        "viewbox": {"x": cx - half, "y": cy - half, "width": SIDE, "height": SIDE},
    }))
    return session


def _endpoint_svg(tmp_path, rotation, flip, wind=180.0):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import weather as router
    session = _event(tmp_path, rotation, flip)
    base._write_session(session, base._payload([(128, 128)], dbz=-5, wind=wind))
    router._pivot_cache.clear()
    with mock.patch("app.services.livetiming_fetcher.livetiming_fetcher.find_cached_session_path",
                    return_value=session):
        r = TestClient(app).get("/api/v1/weather/radar/contours",
                                params={"session": "s", "layer": "precipitationIntensity"})
    router._pivot_cache.clear()
    assert r.status_code == 200, r.text
    return r.json()["svg"]


def _to_screen(vec, rotation, flip, frame_rot):
    fr = math.radians(frame_rot)
    x = vec[0] * math.cos(fr) - vec[1] * math.sin(fr)
    y = vec[0] * math.sin(fr) + vec[1] * math.cos(fr)
    tr = math.radians(rotation)
    x, y = x * math.cos(tr) - y * math.sin(tr), x * math.sin(tr) + y * math.cos(tr)
    return x, (-y if flip else y)


def _off_vertical_deg(vec):
    return math.degrees(math.atan2(abs(vec[0]), vec[1])) if vec[1] > 0 else 180.0


CASES = [(r, f) for r in (0, 45, 90, 200, 357) for f in (False, True)]


@pytest.mark.parametrize("wind", [90.0, 180.0])
@pytest.mark.parametrize("rotation,flip", CASES)
def test_rain_moves_straight_down_on_screen(tmp_path, rotation, flip, wind):
    svg = _endpoint_svg(tmp_path, rotation, flip, wind)
    frame_rot = float(_ROT_GROUP.search(svg).group(1))
    tx, ty = (float(v) for v in _TO.search(svg).groups())
    assert _off_vertical_deg(_to_screen((tx, ty), rotation, flip, frame_rot)) <= 1.0


@pytest.mark.parametrize("rotation,flip", CASES)
def test_streaks_are_upright_on_screen(tmp_path, rotation, flip):
    svg = _endpoint_svg(tmp_path, rotation, flip)
    frame_rot = float(_ROT_GROUP.search(svg).group(1))
    assert not re.search(r"translate\([^)]*\) rotate\(", svg)
    assert _off_vertical_deg(_to_screen((0.0, 1.0), rotation, flip, frame_rot)) <= 1.0
