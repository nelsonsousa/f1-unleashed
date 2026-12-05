"""988 orientation rule."""
import inspect
import json
import math
from pathlib import Path

import pytest

from app.trackmap_core import geometry as svg_generator

TIE_SIN = math.sin(math.radians(5.0))

TRACKS = [
    ("Melbourne", 2171.9392, 1058.6396, 60.0, 359, 60.0),
    ("Shanghai", 1464.1270, 1019.3658, 60.0, 1, 60.0),
    ("Suzuka", 2389.8328, 737.7689, 42.8605, 19, 42.8605),
    ("Miami", 721.7756, 1646.8606, 60.0, 328, -30.0),
    ("Montreal", 2157.7493, 692.8143, 60.0, 343, 60.0),
    ("Monte-Carlo", 1233.7649, 591.9793, -39.7464, 1, -39.7464),
    ("Barcelona", 1496.2863, 537.2255, -57.2251, 0, -57.2251),
    ("Spielberg", 1384.3082, 922.3138, -0.0, 0, -0.0),
    ("Silverstone", 1196.0488, 1903.5113, -0.0, 358, 90.0),
    ("Spa-Francorchamps", 1478.5768, 2247.3356, -0.0, 358, 90.0),
    ("Budapest", 1072.2783, 984.4648, -46.4762, 1, -46.4762),
    ("Zandvoort", 920.8373, 939.4172, 30.0, 359, 30.0),
    ("Monza", 1207.2492, 2653.1197, 30.0, 0, -60.0),
    ("Madrid", 1145.1162, 2040.1265, -13.925, 0, 76.075),
    ("Baku", 899.8506, 2593.2465, 26.0034, 331, -63.9966),
    ("Sepang", 1221.2709, 989.9575, 30.0, 4, 30.0),
    ("Singapore", 1606.8211, 843.7970, -38.3689, 333, -38.3689),
]
TURNED = {"Miami", "Baku", "Monza", "Madrid", "Silverstone", "Spa-Francorchamps"}
SCREEN_HEADING = {"Miami": 358.0, "Baku": 34.9966, "Monza": 60.0, "Madrid": 283.925,
                  "Silverstone": 268.0, "Spa-Francorchamps": 268.0}
ROWS = [pytest.param(*row, id=row[0]) for row in TRACKS]


def _result(raw):
    def pick(*names):
        for n in names:
            if isinstance(raw, dict) and n in raw:
                return raw[n]
            if not isinstance(raw, dict) and hasattr(raw, n):
                return getattr(raw, n)
        raise AssertionError(f"result {raw!r} has none of {names}")
    return {"rotation": pick("rotationDeg", "rotation_deg"), "turned": pick("turned"),
            "quarter": pick("quarter")}


def orient(w0, h0, r0, north):
    fn = getattr(svg_generator, "choose_orientation", None)
    assert fn is not None, "app.services.svg_generator.choose_orientation does not exist yet"
    return _result(fn(w0=w0, h0=h0, r0=r0, north_heading=north))


def mod360(a):
    return a % 360.0


def ang_close(a, b, tol=1e-6):
    d = abs(mod360(a) - mod360(b))
    return min(d, 360.0 - d) <= tol


def hs(north, rotation):
    return mod360(north - rotation)


def padded_scale(w, h, aspect):
    return min(aspect, 1.0) / max(w, h)


def fitted_scale(w, h, aspect):
    return min(aspect / w, 1.0 / h)


def final_dims(w0, h0, res):
    return (h0, w0) if res["turned"] else (w0, h0)



def test_ac1_function_takes_no_container_size():
    fn = getattr(svg_generator, "choose_orientation", None)
    assert fn is not None, "app.services.svg_generator.choose_orientation does not exist yet"
    names = set(inspect.signature(fn).parameters)
    assert not names & {"container", "cw", "ch", "tile", "tile_aspect", "aspect", "container_w",
                        "container_h", "width", "height"}
    assert {"w0", "h0", "r0", "north_heading"} <= names


@pytest.mark.parametrize("w0,h0", [(1.0, 1.0), (1.0, 1e6), (1e6, 1.0), (1e-6, 2e-6), (1000.0, 1050.0)])
@pytest.mark.parametrize("r0", [0.0, -0.0, 60.0, -63.9966, 359.99, 720.0, -400.0])
@pytest.mark.parametrize("north", [None, 0, 0.0, 90, 180, 270, 359.99, 12.5])
def test_ac1_total_and_deterministic(w0, h0, r0, north):
    first = orient(w0, h0, r0, north)
    second = orient(w0, h0, r0, north)
    assert first == second
    assert isinstance(first["turned"], bool)
    assert math.isfinite(first["rotation"])



@pytest.mark.parametrize("w0,h0,expected", [
    (1000.0, 2000.0, True),
    (2000.0, 1000.0, False),
    (1000.0, 1000.0, False),
    (1000.0, 1049.9, False),
    (1000.0, 1050.0, False),
    (1000.0, 1050.1, True),
    (2000.0, 2100.0, False),
    (2000.0, 2100.2, True),
    (1.0, 1.0501, True),
    (1.0, 1.05, False),
    (920.8373, 939.4172, False),
    (1478.5768, 2247.3356, True),
])
def test_ac2_turn_rule_threshold_table(w0, h0, expected):
    assert orient(w0, h0, 30.0, 300)["turned"] is expected


def test_ac2_square_never_turns_for_any_heading():
    for north in (None, 0, 45, 90, 180, 270, 333):
        assert orient(500.0, 500.0, 12.0, north)["turned"] is False



def test_ac3_never_worse_than_todays_padded_scale_on_a_grid():
    sizes = [300.0, 700.0, 1000.0, 1049.0, 1051.0, 1500.0, 2000.0, 2600.0]
    aspects = [0.5 + 0.1 * k for k in range(21)]
    for w0 in sizes:
        for h0 in sizes:
            res = orient(w0, h0, 20.0, 300)
            w, h = final_dims(w0, h0, res)
            for a in aspects:
                assert fitted_scale(w, h, a) >= padded_scale(w0, h0, a) - 1e-12, (w0, h0, a)



@pytest.mark.parametrize("w0,h0,r0,north", [
    (1000.0, 2000.0, 60.0, 328), (1000.0, 2000.0, -13.925, 0), (2000.0, 1000.0, 60.0, 328),
    (1000.0, 2000.0, -0.0, 358), (1000.0, 2000.0, 700.0, None),
])
def test_ac4_quarter_is_exactly_zero_or_plus_minus_ninety(w0, h0, r0, north):
    res = orient(w0, h0, r0, north)
    assert res["quarter"] in (0, 90, -90)
    assert ang_close(res["rotation"], r0 + res["quarter"])
    assert (res["quarter"] != 0) is res["turned"]


@pytest.mark.parametrize("r0", [60.0, 0.0, -0.0, 42.8605, -57.2251])
def test_ac4_not_turned_returns_r0_unchanged_including_negative_zero(r0):
    res = orient(2000.0, 1000.0, r0, 10)
    assert res["turned"] is False and res["quarter"] == 0
    assert res["rotation"] == r0
    assert math.copysign(1.0, res["rotation"]) == math.copysign(1.0, r0)



@pytest.mark.parametrize("name,w0,h0,r0,north,final", ROWS)
def test_ac5_feeding_the_result_back_does_not_turn_again(name, w0, h0, r0, north, final):
    first = orient(w0, h0, r0, north)
    w, h = final_dims(w0, h0, first)
    second = orient(w, h, first["rotation"], north)
    assert second["turned"] is False
    assert second["rotation"] == first["rotation"]



@pytest.mark.parametrize("north,r0,quarter,screen", [
    (328, 60.0, -90, 358.0),
    (331, 26.0034, -90, 34.9966),
    (0, 30.0, -90, 60.0),
    (0, -13.925, 90, 283.925),
    (90, 0.0, 90, 0.0),
    (270, 0.0, -90, 0.0),
])
def test_ac6_quarter_with_north_more_upward_real_values(north, r0, quarter, screen):
    res = orient(1000.0, 2000.0, r0, north)
    assert res["turned"] is True
    assert res["quarter"] == quarter
    assert ang_close(hs(north, res["rotation"]), screen, 1e-3)


OUTSIDE_BAND = [n * 7.5 for n in range(48)
                if abs(math.sin(math.radians(hs(n * 7.5, 20.0)))) >= TIE_SIN]


@pytest.mark.parametrize("north", OUTSIDE_BAND)
def test_ac6_returned_heading_never_closer_to_down_than_the_other_candidate(north):
    r0 = 20.0
    res = orient(1000.0, 2000.0, r0, north)
    other = r0 - 90.0 if res["quarter"] == 90 else r0 + 90.0
    assert math.cos(math.radians(hs(north, res["rotation"]))) >= math.cos(math.radians(hs(north, other))) - 1e-12



@pytest.mark.parametrize("north", [358, 0, 2, 175, 185, 355.1, 4.9, 175.1, 184.9, 180, 5.0 - 0.05])
def test_ac7_tie_band_takes_plus_ninety(north):
    res = orient(1000.0, 2000.0, 0.0, north)
    assert res["turned"] is True
    assert res["quarter"] == 90


def test_ac7_tie_with_negative_zero_r0_like_silverstone_and_spa():
    res = orient(1196.0488, 1903.5113, -0.0, 358)
    assert res["quarter"] == 90 and ang_close(res["rotation"], 90.0)


@pytest.mark.parametrize("north,quarter", [
    (354.5, -90), (354.9, -90), (5.5, 90), (5.1, 90), (174.5, 90), (185.5, -90), (185.1, -90),
])
def test_ac7_just_outside_the_band_follows_the_north_preference(north, quarter):
    assert orient(1000.0, 2000.0, 0.0, north)["quarter"] == quarter


def test_ac7_null_heading_turns_with_plus_ninety_every_call():
    results = {json.dumps(orient(1000.0, 2000.0, 15.0, None), sort_keys=True) for _ in range(5)}
    assert len(results) == 1
    res = orient(1000.0, 2000.0, 15.0, None)
    assert res["turned"] is True and res["quarter"] == 90


def test_ac7_null_heading_on_a_landscape_box_does_not_turn():
    assert orient(2000.0, 1000.0, 15.0, None)["turned"] is False



@pytest.mark.parametrize("name", sorted(SCREEN_HEADING))
def test_ac9_screen_heading_of_north_for_the_six_turned_tracks(name):
    _, w0, h0, r0, north, _final = next(r for r in TRACKS if r[0] == name)
    res = orient(w0, h0, r0, north)
    assert res["turned"] is True
    assert ang_close(hs(north, res["rotation"]), SCREEN_HEADING[name], 1e-3)
    off_up = min(mod360(hs(north, res["rotation"])), 360.0 - mod360(hs(north, res["rotation"])))
    assert off_up <= 95.0
    if name == "Miami":
        assert off_up <= 5.0



@pytest.mark.parametrize("name,w0,h0,r0,north,final", ROWS)
def test_ac20_final_rotation_and_turn_flag_per_track(name, w0, h0, r0, north, final):
    res = orient(w0, h0, r0, north)
    assert res["turned"] is (name in TURNED)
    assert ang_close(res["rotation"], final, 1e-3)
    if name not in TURNED:
        assert res["rotation"] == r0


def test_ac20_exactly_six_tracks_turn():
    turned = {r[0] for r in TRACKS if orient(r[1], r[2], r[3], r[4])["turned"]}
    assert turned == TURNED


@pytest.mark.parametrize("name,w0,h0,r0,north,final", ROWS)
def test_ac16_never_smaller_in_any_tile_and_one_to_one_is_zero_gain(name, w0, h0, r0, north, final):
    res = orient(w0, h0, r0, north)
    w, h = final_dims(w0, h0, res)
    for a in (1.2, 1.2165, 16 / 9, 4 / 3, 1.0):
        assert fitted_scale(w, h, a) / padded_scale(w0, h0, a) - 1.0 >= -1e-12
    assert fitted_scale(w, h, 1.0) / padded_scale(w0, h0, 1.0) - 1.0 == pytest.approx(0.0, abs=1e-12)


def _gain(w0, h0, res, aspect):
    w, h = final_dims(w0, h0, res)
    return fitted_scale(w, h, aspect) / padded_scale(w0, h0, aspect) - 1.0


@pytest.mark.parametrize("name,w0,h0,r0,north,final", ROWS)
def test_ac20_gain_table_at_the_reference_tile(name, w0, h0, r0, north, final):
    res = orient(w0, h0, r0, north)
    if name == "Budapest":
        want, want_measured = 0.0892, 0.0892
    elif name == "Zandvoort":
        want, want_measured = 0.0, 0.0
    else:
        want, want_measured = 0.20, 0.2165
    assert _gain(w0, h0, res, 1.2) == pytest.approx(want, abs=5e-5)
    assert _gain(w0, h0, res, 1.2165) == pytest.approx(want_measured, abs=5e-5)


def test_ac20_miami_scale_in_the_measured_tile():
    w0, h0 = 721.7756, 1646.8606
    res = orient(w0, h0, 60.0, 328)
    w, h = final_dims(w0, h0, res)
    cw, ch = 618.0, 508.0
    assert min(cw / w, ch / h) == pytest.approx(0.375, abs=0.001)
    assert min(cw / w, ch / h) > min(cw, ch) / max(w0, h0) * 1.19


def test_ac20_landscape_tracks_never_change_rotation():
    for name, w0, h0, r0, north, final in TRACKS:
        if name in TURNED:
            continue
        assert orient(w0, h0, r0, north)["rotation"] == r0, name



CACHE = Path("/workspace/data/dockerData-1988/cache/2026")
EXPECTED_FINAL = {r[0]: r[5] for r in TRACKS}


def _events():
    if not CACHE.is_dir():
        return []
    return sorted(p for p in CACHE.iterdir() if (p / "trackMetadata.json").is_file())


@pytest.mark.real_data
@pytest.mark.skipif(not CACHE.is_dir(), reason="real track caches not present")
def test_ac20_real_caches_end_in_the_expected_final_rotation_before_or_after_a_rebuild():
    import numpy as np
    events = _events()
    assert events, "no cached events with trackMetadata.json"
    seen = 0
    for ev in events:
        meta = json.loads((ev / "trackMetadata.json").read_text())
        key = ev.name.split("_", 1)[1]
        if key not in EXPECTED_FINAL or meta.get("north_heading_deg") is None:
            continue
        rot = meta["rotation_deg"]
        pts = np.array(meta["centreline_points_pdf"], dtype=float)
        x0, y0, x1, y1 = svg_generator._content_bbox(svg_generator._rotate_points(pts, rot))
        res = orient(x1 - x0, y1 - y0, rot, meta["north_heading_deg"])
        assert ang_close(res["rotation"], EXPECTED_FINAL[key], 0.02), (key, res)
        seen += 1
    assert seen >= 15
