from app.services import weather_contours as wc


def test_the_rain_overlay_is_as_big_as_the_track_map_tile(monkeypatch):
    clip = (50.0, 240.0, 1200.0, 1390.0)
    monkeypatch.setattr(wc, "resolve_track_geom", lambda _d: ((1.0, 2.0), clip, 1.0))
    pivot, rain_clip, rupm = wc.resolve_rain_geom("x")
    assert tuple(rain_clip) == clip
    assert pivot == (1.0, 2.0)
    assert rupm == 1.0


def test_expand_clip_still_scales_around_the_centre():
    assert wc.expand_clip((0.0, 0.0, 100.0, 200.0), 3.0) == (-100.0, -200.0, 200.0, 400.0)
