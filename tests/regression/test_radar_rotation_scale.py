"""Radar rotation scale."""

import asyncio
import hashlib
import inspect
import itertools
import json
import math
import re
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

import numpy as np
import pytest

from app.services import weather_contours as wc
from app.services import weather_radar as wr

PIVOT = (3000.0, 3000.0)
GRID = 256
WIDTH_M = 6400.0
D = 1000.0
GEOMETRY = {"width_m": WIDTH_M, "circuit_frac_x": 0.5, "circuit_frac_y": 0.5,
            "zoom": 12, "tiles": 4}
HEADINGS = [0, 90, 322, 357]


def _red(dbz, centres, radius=6.2):
    red = np.zeros((GRID, GRID), dtype=np.uint8)
    rr, cc = np.mgrid[0:GRID, 0:GRID]
    for (row, col) in centres:
        red[(rr - row) ** 2 + (cc - col) ** 2 <= radius ** 2] = dbz + 32
    return red


def _payload(centres, dbz=-5, wind=None):
    return wc.build_contour_json(_red(dbz, centres), GEOMETRY, wind)


def _north_ring():
    return [(128 - 40, 128)]


def _east_ring():
    return [(128, 128 + 40)]


def _make_event(root, rotation, north_heading, clip_side, name="Race"):
    event = Path(root) / "event"
    session = event / name
    session.mkdir(parents=True, exist_ok=True)
    (event / "trackMap.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 6000 6000">'
        '<g class="track" transform="translate(0,0) rotate(0) scale(1)">'
        '<path d="M2900,2900 L3100,3100"/>'
        f'<g class="start-finish" transform="translate({PIVOT[0]:g},{PIVOT[1]:g})"/>'
        '</g></svg>')
    half = clip_side / 2.0
    (event / "trackMetadata.json").write_text(json.dumps({
        "svg_to_meters": 1.0, "rotation_deg": rotation, "north_heading_deg": north_heading,
        "viewbox": {"x": PIVOT[0] - half, "y": PIVOT[1] - half,
                    "width": clip_side, "height": clip_side},
    }))
    return session


def _heading_kw():
    names = [n for n in inspect.signature(wc.contours_to_track_svg).parameters if "heading" in n]
    return names[0] if names else None


def _render_direct(payload, h, clip=None):
    kw = {}
    name = _heading_kw()
    if name is not None:
        kw[name] = h
    return wc.contours_to_track_svg(payload, PIVOT, 1.0, clip, **kw)


def _clip_centre(svg, band):
    m = re.search(rf'<clipPath id="rainclip-{band}"><path d="([^"]+)"', svg)
    assert m, f"no {band} band polygon in the output"
    nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", m.group(1))]
    xs, ys = nums[0::2], nums[1::2]
    return ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)


def _expect_north(h):
    r = math.radians(h)
    return (PIVOT[0] + D * math.sin(r), PIVOT[1] + D * math.cos(r))


def _expect_east(h):
    r = math.radians(h)
    return (PIVOT[0] + D * math.cos(r), PIVOT[1] - D * math.sin(r))


def _assert_near(got, want, tol=15.0):
    assert math.hypot(got[0] - want[0], got[1] - want[1]) <= tol, (
        f"contour centre {got[0]:.1f},{got[1]:.1f} but expected {want[0]:.1f},{want[1]:.1f}")



_FUNC = re.compile(r"(matrix|translate|scale|rotate)\s*\(\s*([^)]*)\)")


def _mat(transform):
    m = np.eye(3)
    for name, raw in _FUNC.findall(transform or ""):
        a = [float(v) for v in re.split(r"[\s,]+", raw.strip()) if v]
        if name == "translate":
            t = np.array([[1, 0, a[0]], [0, 1, a[1] if len(a) > 1 else 0], [0, 0, 1]])
        elif name == "scale":
            sy = a[1] if len(a) > 1 else a[0]
            t = np.array([[a[0], 0, 0], [0, sy, 0], [0, 0, 1]])
        elif name == "rotate":
            r = math.radians(a[0])
            t = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
        else:
            t = np.array([[a[0], a[2], a[4]], [a[1], a[3], a[5]], [0, 0, 1]])
        m = m @ t
    return m


def _drops(svg):
    """Drops."""
    root = ElementTree.fromstring(f'<svg xmlns="http://www.w3.org/2000/svg">{svg}</svg>')
    parent = {c: p for p in root.iter() for c in p}
    out = []
    for el in root.iter("{http://www.w3.org/2000/svg}path"):
        if el.get("fill") not in wc.RAIN_DROP_SHADES:
            continue
        chain, node = [], el
        while node is not None:
            chain.append(node)
            node = parent.get(node)
        m = np.eye(3)
        for node in reversed(chain):
            m = m @ _mat(node.get("transform"))
        nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", el.get("d"))]
        xs, ys = nums[0::2], nums[1::2]
        out.append((m, max(xs) - min(xs), max(ys) - min(ys)))
    return out


def _streak_px(svg, clip_side):
    """Streak px."""
    px_per_unit = min(700.0, 480.0) / clip_side
    m, w, h = _drops(svg)[0]
    return (h * np.linalg.norm(m[:2, :2] @ [0, 1]) * px_per_unit,
            w * np.linalg.norm(m[:2, :2] @ [1, 0]) * px_per_unit)


def _trace_payload():
    return _payload([(128, 128)], dbz=-15)


def _render_clip(root, side):
    session = _make_event(root, 0, 0, side)
    piv, clip, rupm = wc.resolve_track_geom(session)[:3]
    assert piv == PIVOT and rupm == 1.0
    assert abs((clip[2] - clip[0]) - side) < 1e-6
    return wc.contours_to_track_svg(_trace_payload(), piv, rupm, clip)



def test_contours_to_track_svg_accepts_a_north_heading_parameter():
    assert _heading_kw() is not None, (
        "contours_to_track_svg takes no heading parameter: "
        f"{list(inspect.signature(wc.contours_to_track_svg).parameters)}")


@pytest.mark.parametrize("h", HEADINGS)
def test_ac2_ring_due_north_lands_at_sf_plus_d_sin_h_cos_h(h):
    svg = _render_direct(_payload(_north_ring()), h, clip=(0, 0, 6000, 6000))
    _assert_near(_clip_centre(svg, "mist"), _expect_north(h))


@pytest.mark.parametrize("h", HEADINGS)
def test_ac2_ring_due_east_lands_at_sf_plus_d_cos_h_minus_sin_h(h):
    svg = _render_direct(_payload(_east_ring()), h, clip=(0, 0, 6000, 6000))
    _assert_near(_clip_centre(svg, "mist"), _expect_east(h))


def test_ac2_distance_from_sf_is_preserved_by_the_rotation():
    for h in HEADINGS:
        svg = _render_direct(_payload(_north_ring()), h, clip=(0, 0, 6000, 6000))
        c = _clip_centre(svg, "mist")
        assert abs(math.hypot(c[0] - PIVOT[0], c[1] - PIVOT[1]) - D) <= 15.0


GOLDEN = {"h0_default_clip": "42734313f0bb9359a1fe6d6ac441139ad0291824723c72046cadc76d2710fe8b", "ref_height": 11.73}


def _golden_input():
    return _payload([(128 - 8, 128 + 4), (128, 128)], wind=270.0)


def test_ac2_heading_zero_output_is_byte_identical_to_the_pre_fix_output():
    default = _render_direct(_golden_input(), 0)
    assert hashlib.sha256(default.encode()).hexdigest() == GOLDEN["h0_default_clip"]
    explicit = _render_direct(_golden_input(), 0, clip=(2700.0, 2700.0, 3300.0, 3300.0))
    assert explicit == default


def _write_session(session, payload):
    wdir = session / "weather"
    wdir.mkdir(parents=True, exist_ok=True)
    (wdir / "20261106T161156Z_precipitationIntensity.json").write_text(json.dumps(payload))


def _endpoint_svg(tmp_path, h, payload):
    from fastapi.testclient import TestClient

    from app.main import app
    from app.routers import weather as router
    session = _make_event(tmp_path, 90, h, 6000)
    _write_session(session, payload)
    router._pivot_cache.clear()
    with mock.patch("app.services.livetiming_fetcher.livetiming_fetcher.find_cached_session_path",
                    return_value=session):
        r = TestClient(app).get("/api/v1/weather/radar/contours",
                                params={"session": "s", "layer": "precipitationIntensity"})
    router._pivot_cache.clear()
    assert r.status_code == 200, r.text
    return r.json()["svg"]


@pytest.mark.parametrize("h", [90, 322, 357])
def test_ac2_contours_endpoint_places_north_and_east_rings_with_the_session_heading(tmp_path, h):
    north = _endpoint_svg(tmp_path / "n", h, _payload(_north_ring()))
    east = _endpoint_svg(tmp_path / "e", h, _payload(_east_ring()))
    _assert_near(_clip_centre(north, "mist"), _expect_north(h))
    _assert_near(_clip_centre(east, "mist"), _expect_east(h))


def test_ac2_capture_loop_stored_track_rain_uses_the_session_heading(tmp_path, monkeypatch):
    h = 90
    session = _make_event(tmp_path, 90, h, 6000, name="Practice1")
    calls = {"n": 0}

    async def fake_poll(_d=None):
        return 1_700_000_000

    async def fake_fetch(_d, snapshot=None, offset_s=0):
        calls["n"] += 1
        return (_red(-5, _north_ring()), dict(GEOMETRY)) if calls["n"] == 1 else None

    monkeypatch.setattr(wr, "poll_snapshot", fake_poll)

    monkeypatch.setattr(wr, "fetch_composite", fake_fetch)
    monkeypatch.setattr(wr, "_latest_wind_direction_deg", lambda _d: None)
    monkeypatch.setattr(wr, "raw_dbz_png", lambda _r: b"")
    monkeypatch.setattr(wr, "save_tile", lambda *a, **k: None)
    monkeypatch.setattr(wr, "READY_WAIT_TIMEOUT_S", 0, raising=False)

    async def scenario():
        cap = wr.WeatherRadarCapture()
        cap.start(session, "Brazil")
        for _ in range(100):
            if wr.read_snapshot_records(session):
                break
            await asyncio.sleep(0.05)
        task = cap._task
        cap.stop()
        try:
            await asyncio.wait_for(task, 2)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass

    asyncio.run(scenario())
    records = wr.read_snapshot_records(session)
    assert records, "capture loop stored no snapshot record"
    assert records[0]["track_rain"]["north_heading_deg"] == h



def _slant_bearing(svg):
    m = _drops(svg)[0][0]
    ax, ay = m[:2, :2] @ [0, 1]
    return math.degrees(math.atan2(ax, ay)) % 360.0


def _ang(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


@pytest.mark.parametrize("h", HEADINGS)
@pytest.mark.parametrize("wind_from", [270.0, 45.0])
def test_ac3_streak_axis_is_rotated_by_the_same_heading_offset(h, wind_from):
    svg = _render_direct(_payload(_north_ring(), wind=wind_from), h, clip=(0, 0, 6000, 6000))
    b = (wind_from + 180.0) % 360.0
    got = _slant_bearing(svg)
    assert _ang(got, (b + h) % 360.0) <= 1.5, (
        f"streak axis at raw bearing {got:.1f}, expected {(b + h) % 360.0:.1f} "
        f"(wind from {wind_from}, north heading {h})")




def test_ac4_streak_height_in_px_is_equal_across_brazil_and_silverstone(tmp_path):
    hb = _streak_px(_render_clip(tmp_path / "b", 1156), 1156)[0]
    hs = _streak_px(_render_clip(tmp_path / "s", 1904), 1904)[0]
    assert abs(hb - hs) / hs <= 0.01, f"Brazil {hb:.3f} px vs Silverstone {hs:.3f} px tall"


def test_ac4_streak_width_in_px_is_equal_across_brazil_and_silverstone(tmp_path):
    wb = _streak_px(_render_clip(tmp_path / "b", 1156), 1156)[1]
    ws = _streak_px(_render_clip(tmp_path / "s", 1904), 1904)[1]
    assert abs(wb - ws) / ws <= 0.01, f"Brazil {wb:.4f} px vs Silverstone {ws:.4f} px wide"


def test_ac4_brazil_trace_streak_is_at_least_1_5x_its_size_at_the_reference_clip(tmp_path):
    brazil = _streak_px(_render_clip(tmp_path / "b", 1156), 1156)[0] * 1156
    reference = _streak_px(_render_clip(tmp_path / "r", 600), 600)[0] * 600
    assert brazil / reference >= 1.5, f"Brazil streak is {brazil / reference:.3f}x the reference-clip size"


def _raw_height(svg):
    m, _, h = _drops(svg)[0]
    return h * float(np.linalg.norm(m[:2, :2] @ [0, 1]))


def test_ac4_reference_clip_keeps_the_current_streak_size(tmp_path):
    assert _raw_height(_render_clip(tmp_path, 600)) == pytest.approx(GOLDEN["ref_height"], rel=0.005)


def test_ac4_tile_spacing_in_px_is_equal_across_brazil_and_silverstone(tmp_path):
    def spacing_px(side):
        svg = _render_clip(tmp_path / str(side), side)
        density = wc.BAND_STYLE["trace"]["density"]
        pts = _drops(svg)[::density]
        xs = sorted({round(float(m[0, 2]), 1) for m, _, _ in pts})
        gaps = [b - a for a, b in itertools.pairwise(xs) if b - a > 1.0]
        assert gaps, "no repeating tile columns found"
        return min(gaps) * 480.0 / side
    sb, ss = spacing_px(1156), spacing_px(1904)
    assert abs(sb - ss) / ss <= 0.01, f"tile spacing Brazil {sb:.2f} px vs Silverstone {ss:.2f} px"


def test_ac4_negative_a_smaller_clip_gets_proportionally_smaller_streaks(tmp_path):
    small = _raw_height(_render_clip(tmp_path / "a", 300))
    ref = _raw_height(_render_clip(tmp_path / "b", 600))
    assert small / ref == pytest.approx(0.5, rel=0.01), f"300 clip streak is {small / ref:.3f}x the 600 clip streak, expected 0.5"
