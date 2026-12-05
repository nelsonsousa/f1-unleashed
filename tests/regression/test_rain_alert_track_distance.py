import numpy as np

from app.services import weather_contours as wc

GEO = {"circuit_frac_x": 0.5, "circuit_frac_y": 0.5, "width_m": 10240.0, "zoom": 12, "tiles": 4, "raster_px": 1024}
CENTRELINE = [(float(x), 0.0) for x in range(0, 1001, 10)]
CORNERS = [(0.0, "1"), (990.0, "4")]


def _track():
    return wc.build_alert_track(CENTRELINE, CORNERS, 1000.0, (0.0, 0.0), 1.0, 0.0, GEO)


def _dbz_with_spot(row, col):
    z = np.full((1024, 1024), -20, dtype=int)
    z[row, col] = -5
    return z


def test_distance_is_to_the_closest_track_point_not_the_reference():
    alert = wc.track_alert(_dbz_with_spot(512, 512 + 100 + 30), GEO, _track())
    assert alert["rain"] is True
    assert alert["over_circuit"] is False
    assert alert["distance_m"] == 300
    assert alert["bearing_deg"] == 90
    assert alert["near_corner"] == "T4"


def test_rain_on_a_stretch_without_corners_names_the_nearest_corner():
    alert = wc.track_alert(_dbz_with_spot(512, 512 + 50), GEO, _track())
    assert alert["over_circuit"] is False
    assert alert["over_text"] == "near T4"
    assert wc.alert_message(alert) == "Rain detected over circuit near T4"


def test_no_rain_gives_no_alert():
    z = np.full((1024, 1024), -20, dtype=int)
    assert wc.track_alert(z, GEO, _track()) == {"rain": False}


def test_nearest_corner_follows_the_closest_track_point():
    alert = wc.track_alert(_dbz_with_spot(512 - 20, 512 - 30), GEO, _track())
    assert alert["near_corner"] == "T1"


def test_message_shows_under_one_km_then_km_with_one_decimal():
    base = {"rain": True, "over_circuit": False, "bearing_deg": 67, "near_corner": "T4"}
    assert wc.alert_message({**base, "distance_m": 300}) == "Rain detected <1km ENE of T4"
    assert wc.alert_message({**base, "distance_m": 999}) == "Rain detected <1km ENE of T4"
    assert wc.alert_message({**base, "distance_m": 1540}) == "Rain detected 1.5km ENE of T4"
    assert wc.alert_message({"rain": True, "over_circuit": True, "distance_m": 0}) == "Rain detected over circuit"
    assert wc.alert_message({**base, "distance_m": 0, "over_text": "T4-T7, T11"}) == "Rain detected over T4-T7, T11"
    assert wc.alert_message({"rain": False}) == "clear"


def test_message_without_a_corner_keeps_the_legacy_wording():
    legacy = {"rain": True, "distance_m": 12300, "bearing_deg": 90}
    assert wc.alert_message(legacy) == "Rain detected 12.3km E of circuit"


def test_rain_clip_covers_three_times_the_display_area():
    assert wc.expand_clip((0.0, 0.0, 100.0, 200.0), 3.0) == (-100.0, -200.0, 200.0, 400.0)
    assert wc.expand_clip(None, 3.0) is None


RING_CENTRELINE = [(float(x), 0.0) for x in range(0, 1001, 10)]
RING_CORNERS = [(float(i * 100), str(i + 1)) for i in range(10)]


def _ring_track():
    return wc.build_alert_track(RING_CENTRELINE, RING_CORNERS, 1000.0, (0.0, 0.0), 1.0, 0.0, GEO)


def _band_rain(col0, col1):
    z = np.full((1024, 1024), -20, dtype=int)
    z[:, col0:col1] = -5
    return z


def test_search_radius_is_the_largest_circle_inside_the_tiles():
    z = np.full((1024, 1024), -20, dtype=int)
    z[512, 5] = -5
    assert wc.track_alert(z, GEO, _track()) == {"rain": False}
    z[512, 110] = -5
    alert = wc.track_alert(z, GEO, _track())
    assert alert["rain"] is True
    assert alert["search_radius_m"] == 4620


def test_rain_beyond_the_circle_corner_of_the_tiles_is_ignored():
    z = np.full((1024, 1024), -20, dtype=int)
    z[0, 1023] = -5
    assert wc.track_alert(z, GEO, _track()) == {"rain": False}


def test_rain_over_the_whole_circuit_says_over_circuit():
    alert = wc.track_alert(_band_rain(500, 700), GEO, _ring_track())
    assert alert["over_circuit"] is True
    assert wc.alert_message(alert) == "Rain detected over circuit"


def test_rain_over_part_of_the_circuit_names_the_corners_as_ranges():
    z = np.full((1024, 1024), -20, dtype=int)
    z[:, 535:556] = -5
    z[:, 595] = -5
    alert = wc.track_alert(z, GEO, _ring_track())
    assert alert["over_circuit"] is False
    assert alert["over_text"] == "T3-T6, T9-T10"
    assert wc.alert_message(alert) == "Rain detected over T3-T6, T9-T10"


def test_rain_just_over_100_m_away_is_a_distance_not_over_the_circuit():
    z = np.full((1024, 1024), -20, dtype=int)
    z[512 + 11, 512 + 50] = -5
    alert = wc.track_alert(z, GEO, _ring_track())
    assert "over_text" not in alert
    assert alert["distance_m"] == 110
