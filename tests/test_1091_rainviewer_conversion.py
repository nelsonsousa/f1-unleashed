"""1091 rainviewer conversion."""

import io

import numpy as np
import pytest
from PIL import Image

from app.services import weather_radar as wr
from app.services.rainviewer_colors import UNIVERSAL_BLUE
from tests.helpers.fake_rainviewer import INTERLAGOS

SILVERSTONE = (52.0786, -1.0169)


def rgba(hexv):
    v = int(hexv, 16)
    return [(v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255, v & 255]


@pytest.mark.parametrize("hexv,dbz", [
    ("cec08796", 10), ("0088bfff", 23), ("005588ff", 30), ("88ddeeff", 15)])
def test_known_universal_blue_colours_decode_to_their_dbz(hexv, dbz):
    grid = np.array([[rgba(hexv)]], dtype=np.uint8)
    assert wr.rainviewer_dbz(grid)[0, 0] == dbz


def test_the_embedded_table_has_the_universal_blue_colours():
    assert len({c for c, _ in UNIVERSAL_BLUE}) >= 150
    assert dict(UNIVERSAL_BLUE)["cec08796"] == 10
    assert max(d for _, d in UNIVERSAL_BLUE) >= 75


def test_transparent_pixels_are_no_rain_and_stored_as_12():
    grid = np.zeros((2, 2, 4), dtype=np.uint8)
    assert (wr.rainviewer_dbz(grid) == wr.NO_RAIN_DBZ).all()
    assert (wr.dbz_to_red(wr.rainviewer_dbz(grid)) == 12).all()


def test_stored_encoding_is_dbz_plus_32_and_round_trips_through_the_contour_decoder():
    from app.services import weather_contours as wc
    grid = np.array([[rgba("0088bfff"), rgba("cec08796")]], dtype=np.uint8)
    red = wr.dbz_to_red(wr.rainviewer_dbz(grid))
    assert red.tolist() == [[55, 42]]
    assert wc.dbz_from_red(red).tolist() == [[23, 10]]


def test_a_colour_off_by_one_resamples_to_the_nearest_table_colour():
    grid = np.array([[[0x00, 0x88, 0xBE, 0xFF]]], dtype=np.uint8)
    assert wr.rainviewer_dbz(grid)[0, 0] == 23


def test_any_coloured_pixel_counts_as_rain_and_a_clear_tile_does_not():
    wet = np.zeros((4, 4, 4), dtype=np.uint8)
    wet[1, 1] = rgba("cec08796")
    assert wr.rain_mask(wr.dbz_to_red(wr.rainviewer_dbz(wet))).sum() == 1
    dry = np.zeros((4, 4, 4), dtype=np.uint8)
    assert not wr.rain_mask(wr.dbz_to_red(wr.rainviewer_dbz(dry))).any()


def test_crop_keeps_the_central_square_of_the_512_tile():
    arr = np.zeros((512, 512), dtype=np.uint8)
    arr[0, 0] = 9
    arr[255, 255] = 7
    arr[128, 128] = 5
    arr[383, 383] = 6
    arr[127, 127] = 4
    out = wr.crop_center(arr, 256)
    assert out.shape == (256, 256)
    assert out[127, 127] == 7 and out[0, 0] == 5 and out[255, 255] == 6
    assert 9 not in out and 4 not in out


def test_the_stored_png_is_the_cropped_rgba_in_the_original_palette():
    arr = np.zeros((512, 512, 4), dtype=np.uint8)
    arr[0:4, 0:4] = rgba("0088bfff")
    arr[250:260, 250:260] = rgba("0088bfff")
    buf = io.BytesIO()
    Image.fromarray(arr, "RGBA").save(buf, format="PNG")
    n = wr.crop_px(INTERLAGOS[0])
    crop = wr.rainviewer_tile_crop(buf.getvalue(), n)
    assert crop.shape == (n, n, 4)
    stored = np.asarray(Image.open(io.BytesIO(wr.rgba_png(crop))))
    assert stored.shape == (n, n, 4)
    assert (stored == crop).all()
    assert (stored[..., 3] == 255).sum() == 100
    assert (stored[..., 3] == 0).sum() == n * n - 100
    red = wr.rgba_to_red(stored)
    assert (red == 55).sum() == 100 and red[0, 0] == 12


def test_crop_is_a_100_km_square_at_the_circuit_latitude():
    assert wr.crop_px(INTERLAGOS[0]) == pytest.approx(179, abs=1)
    assert wr.crop_px(SILVERSTONE[0]) == pytest.approx(266, abs=2)
    geo = wr.frame_geometry(INTERLAGOS[0])
    assert (geo["width_m"], geo["zoom"], geo["raster_px"]) == (100_000, 7, wr.crop_px(INTERLAGOS[0]))
    assert (geo["circuit_frac_x"], geo["circuit_frac_y"], geo["max_window_km"]) == (0.5, 0.5, 100)
    assert 100_000 / geo["raster_px"] == pytest.approx(wr.meters_per_pixel(INTERLAGOS[0]), rel=0.01)


def test_meters_per_pixel_at_interlagos_and_silverstone():
    assert wr.meters_per_pixel(INTERLAGOS[0]) == pytest.approx(559.9, rel=0.002)
    assert wr.meters_per_pixel(SILVERSTONE[0]) < wr.meters_per_pixel(INTERLAGOS[0])


def test_bullseye_is_half_the_smaller_side_of_the_centreline_bbox_in_metres(tmp_path):
    ev = tmp_path / "ev"
    (ev / "Race").mkdir(parents=True)
    (ev / "trackMetadata.json").write_text(
        '{"centreline_points_pdf": [[0, 0], [100, 40], [50, 80]], "svg_to_meters": 10.0}')
    assert wr.track_bullseye_m(ev / "Race") == pytest.approx(400.0)


def test_bullseye_falls_back_to_1500_when_the_track_is_unavailable(tmp_path):
    (tmp_path / "ev" / "Race").mkdir(parents=True)
    assert wr.track_bullseye_m(tmp_path / "ev" / "Race") == 1500.0


def test_alert_track_is_placed_in_the_256_frame():
    from app.services import weather_contours as wc
    geo = wr.frame_geometry(INTERLAGOS[0])
    track = wc.build_alert_track([(0.0, 0.0), (10.0, 0.0)], [], 100.0, (0.0, 0.0), 1.0, 0.0, geo)
    assert track["px"][0] == pytest.approx(geo["raster_px"] / 2)
    assert track["py"][0] == pytest.approx(geo["raster_px"] / 2)


def test_mini_radar_window_rule_still_works_on_the_frame_geometry():
    geo = wr.frame_geometry(INTERLAGOS[0])
    n = geo["raster_px"]
    red = np.full((n, n), 12, dtype=np.uint8)
    red[0:4, 0:4] = 42
    assert wr.mini_radar_visible(red, geo) is False
    red[n // 2, n // 2 + 20] = 42
    assert wr.mini_radar_visible(red, geo) is True
