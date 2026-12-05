import json
import math
import re
from pathlib import Path
from unittest import mock

import pytest

from app.services import weather_contours as wc
from tests.regression import test_radar_rotation_scale as base

SIDE = 1500.0
_TO = re.compile(r'<animateTransform[^>]*from="0,0" to="(-?[\d.]+),(-?[\d.]+)" dur="(\d+)ms"')


def _event(root, rotation):
    event = Path(root) / "event"
    session = event / "Race"
    session.mkdir(parents=True, exist_ok=True)
    (event / "trackMap.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 6000 6000">'
        f'<g class="track" transform="translate(0,0) rotate({rotation}) scale(1)">'
        '<path d="M2900,2900 L3100,3100"/>'
        f'<g class="start-finish" transform="translate({base.PIVOT[0]:g},{base.PIVOT[1]:g})"/>'
        '</g></svg>')
    half = SIDE / 2.0
    theta = math.radians(rotation)
    cx = base.PIVOT[0] * math.cos(theta) - base.PIVOT[1] * math.sin(theta)
    cy = base.PIVOT[0] * math.sin(theta) + base.PIVOT[1] * math.cos(theta)
    (event / "trackMetadata.json").write_text(json.dumps({
        "svg_to_meters": 1.0, "rotation_deg": rotation, "north_heading_deg": 0.0,
        "viewbox": {"x": cx - half, "y": cy - half,
                    "width": SIDE, "height": SIDE},
    }))
    return session


def _endpoint_svg(tmp_path, rotation):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import weather as router
    session = _event(tmp_path, rotation)
    base._write_session(session, base._payload([(128, 128)], dbz=-5, wind=180.0))
    router._pivot_cache.clear()
    with mock.patch("app.services.livetiming_fetcher.livetiming_fetcher.find_cached_session_path",
                    return_value=session):
        r = TestClient(app).get("/api/v1/weather/radar/contours",
                                params={"session": "s", "layer": "precipitationIntensity"})
    router._pivot_cache.clear()
    assert r.status_code == 200, r.text
    return r.json()["svg"]


def _speed(svg):
    tx, ty, dur = _TO.search(svg).groups()
    return math.hypot(float(tx), float(ty)) / int(dur)


def test_resolve_display_side_is_the_longer_side_of_the_display_viewbox(tmp_path):
    session = _event(tmp_path, 45)
    assert wc.resolve_display_side(session) == pytest.approx(SIDE)


def test_resolve_display_side_is_none_without_metadata(tmp_path):
    assert wc.resolve_display_side(tmp_path / "nowhere" / "Race") is None


def test_drop_size_does_not_depend_on_the_track_rotation(tmp_path):
    flat = base._raw_height(_endpoint_svg(tmp_path / "flat", 0))
    turned = base._raw_height(_endpoint_svg(tmp_path / "turned", 45))
    assert turned == pytest.approx(flat, rel=0.02)


def test_drop_speed_does_not_depend_on_the_track_rotation(tmp_path):
    flat = _speed(_endpoint_svg(tmp_path / "flat", 0))
    turned = _speed(_endpoint_svg(tmp_path / "turned", 45))
    assert turned == pytest.approx(flat, rel=0.02)
