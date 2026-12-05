"""Radar heading resolution."""

import json
from unittest import mock

import pytest

from app.services import weather_contours as wc
from tests.regression.test_radar_rotation_scale import (
    _assert_near,
    _clip_centre,
    _expect_north,
    _make_event,
    _north_ring,
    _payload,
    _write_session,
)


def _session(tmp_path):
    session = tmp_path / "event" / "Race"
    session.mkdir(parents=True)
    return session


def test_resolve_north_heading_returns_value_from_track_metadata(tmp_path):
    session = _session(tmp_path)
    (session.parent / "trackMetadata.json").write_text(json.dumps({"north_heading_deg": 357}))
    got = wc.resolve_north_heading(session)
    assert isinstance(got, float)
    assert got == 357.0


def test_resolve_north_heading_is_zero_when_file_missing(tmp_path):
    assert wc.resolve_north_heading(_session(tmp_path)) == 0.0


@pytest.mark.parametrize("text", ["{not json", "", "[1, 2]", '{"north_heading_deg": "abc"}'])
def test_resolve_north_heading_is_zero_when_file_malformed(tmp_path, text):
    session = _session(tmp_path)
    (session.parent / "trackMetadata.json").write_text(text)
    assert wc.resolve_north_heading(session) == 0.0


def test_resolve_north_heading_is_zero_when_key_absent(tmp_path):
    session = _session(tmp_path)
    (session.parent / "trackMetadata.json").write_text(json.dumps({"svg_to_meters": 1.0}))
    assert wc.resolve_north_heading(session) == 0.0


@pytest.mark.parametrize("h", [90, 322])
def test_preview_route_renders_with_the_heading_from_track_metadata(tmp_path, h):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import weather as router
    session = _make_event(tmp_path, 90, h, 6000)
    _write_session(session, _payload(_north_ring()))
    router._pivot_cache.clear()
    with mock.patch("app.services.livetiming_fetcher.livetiming_fetcher.find_cached_session_path",
                    return_value=session):
        r = TestClient(app).get("/api/v1/weather/radar/contours/preview",
                                params={"session": "s", "band": "mist",
                                        "layer": "precipitationIntensity"})
    router._pivot_cache.clear()
    assert r.status_code == 200, r.text
    _assert_near(_clip_centre(r.json()["svg"], "mist"), _expect_north(h))
