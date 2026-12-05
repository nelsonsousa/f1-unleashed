import logging
import re
from datetime import datetime, timezone
from typing import Optional
from pathlib import Path
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, Response

from app import settings
from app.services.weather_radar import (
    LAYERS, latest_cached_tile,
    radar_capture,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_DEFAULT_RADAR_LAYER = settings.get("weather.radar.defaultLayer", "precipitationIntensity")


@router.get("/weather/radar/latest")
def radar_latest(
    session: str = Query(..., description="Session cache key, e.g. 2026_1287_Barcelona_11307_Race"),
    layer: str = Query(_DEFAULT_RADAR_LAYER,
                        description="Radar layer; only precipitationIntensity"),
    t: Optional[int] = Query(
        None,
        description="If set, returns the tile closest to this UTC ms timestamp "
                    "(used by replays so the rain matches the playback clock); "
                    "if omitted, returns the latest cached tile.",
    ),
):
    """Radar latest."""
    if layer not in LAYERS:
        raise HTTPException(status_code=400, detail=f"Unknown layer; use one of {LAYERS}")
    from app.services.livetiming_fetcher import livetiming_fetcher
    session_dir = livetiming_fetcher.find_cached_session_path(session)
    if session_dir is None:
        return Response(status_code=204)
    if t is not None:
        from app.services.weather_radar import cached_tile_at
        target = datetime.fromtimestamp(t / 1000.0, tz=timezone.utc)
        path = cached_tile_at(session_dir, layer, target)
    else:
        path = latest_cached_tile(session_dir, layer)
    if path is None:
        return Response(status_code=204)
    from app.services.weather_radar import latest_snapshot_record
    target_utc = (datetime.fromtimestamp(t / 1000.0, tz=timezone.utc)
                  if t is not None else None)
    newest = latest_snapshot_record(session_dir, target_utc)
    if newest and newest.get("clear"):
        try:
            tile_ts = datetime.strptime(path.stem.split("_", 1)[0], "%Y%m%dT%H%M%SZ").replace(
                tzinfo=timezone.utc)
        except ValueError:
            tile_ts = None
        clear_ts = _parse_iso_utc(newest.get("fetched_at"))
        if tile_ts is None or (clear_ts is not None and clear_ts > tile_ts):
            return Response(status_code=204)
    return FileResponse(
        path, media_type="image/png",
        headers={"Cache-Control": "no-store", "X-Tile-Id": path.stem},
    )


def _parse_iso_utc(raw):
    try:
        return datetime.strptime(raw, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


_SAFE_FRAME_FILENAME = re.compile(
    r"^(?:forecast/)?(?:\d{8}T\d{6}Z|s\d+_v\d{8}T\d{6}Z)_[A-Za-z0-9]+\.png$")


@router.get("/weather/radar/frame")
def radar_frame(
    session: str = Query(..., description="Session cache key, e.g. 2026_1287_Barcelona_11307_Race"),
    file: str = Query(..., description="Frame filename from the weatherTiles miniRadar frames"),
):
    """Radar frame."""
    if not _SAFE_FRAME_FILENAME.match(file):
        raise HTTPException(status_code=400, detail="Invalid frame filename")
    from app.services.livetiming_fetcher import livetiming_fetcher
    session_dir = livetiming_fetcher.find_cached_session_path(session)
    if session_dir is None:
        return Response(status_code=204)
    root = (Path(session_dir) / "weather").resolve()
    path = (root / file).resolve()
    if root not in path.parents or not path.is_file():
        return Response(status_code=204)
    return FileResponse(
        path, media_type="image/png",
        headers={"Cache-Control": "public, no-cache"},
    )


_pivot_cache: dict = {}


def _resolve_track_geom(session_dir):
    """Resolve track geom."""
    key = str(session_dir)
    if key in _pivot_cache:
        return _pivot_cache[key]
    from app.services.weather_contours import resolve_rain_geom
    _pivot_cache[key] = resolve_rain_geom(session_dir)
    return _pivot_cache[key]


def _fall_rotation(session_dir):
    from app.services.weather_contours import resolve_fall_rotation
    return resolve_fall_rotation(session_dir)


def _display_side(session_dir):
    from app.services.weather_contours import resolve_display_side
    return resolve_display_side(session_dir)


def _north_heading(session_dir):
    from app.services.weather_contours import resolve_north_heading
    return resolve_north_heading(session_dir)


@router.get("/weather/radar/contours")
def radar_contours(
    session: str = Query(..., description="Session cache key, e.g. 2026_1289_Silverstone_11326_Race"),
    layer: str = Query(_DEFAULT_RADAR_LAYER, description="Radar layer"),
    t: Optional[int] = Query(
        None,
        description="If set, the contour set closest at/before this UTC ms "
                    "(replay); if omitted, the latest cached set.",
    ),
):
    """Radar contours."""
    if layer not in LAYERS:
        raise HTTPException(status_code=400, detail=f"Unknown layer; use one of {LAYERS}")
    import json as _json
    from app.services.livetiming_fetcher import livetiming_fetcher
    from app.services.weather_radar import cached_contours_at, latest_contours
    from app.services.weather_contours import contours_to_track_svg
    session_dir = livetiming_fetcher.find_cached_session_path(session)
    if session_dir is None:
        return Response(status_code=204)
    if t is not None:
        target = datetime.fromtimestamp(t / 1000.0, tz=timezone.utc)
        path = cached_contours_at(session_dir, layer, target)
    else:
        path = latest_contours(session_dir, layer)
    if path is None:
        return Response(status_code=204)
    try:
        payload = _json.loads(path.read_text())
    except (OSError, ValueError):
        return Response(status_code=204)
    pivot, clip, raw_units_per_meter = _resolve_track_geom(session_dir)
    svg = (contours_to_track_svg(payload, pivot, raw_units_per_meter, clip,
                                 north_heading_deg=_north_heading(session_dir),
                                 display_side=_display_side(session_dir),
                                 fall_rotation_deg=_fall_rotation(session_dir))
           if pivot and raw_units_per_meter else "")
    return JSONResponse(
        {"svg": svg, "alert": payload.get("alert")},
        headers={"Cache-Control": "no-store", "X-Tile-Id": path.stem},
    )


_SAFE_TILE_FILENAME = re.compile(r"^\d{8}T\d{6}Z_[A-Za-z0-9]+\.svg$")


@router.get("/weather/radar/tile")
def radar_tile(
    session: str = Query(..., description="Session cache key, e.g. 2026_1287_Barcelona_11307_Race"),
    file: str = Query(..., description="Tile filename carried by the weatherTiles bus message"),
):
    """Radar tile."""
    if not _SAFE_TILE_FILENAME.match(file):
        raise HTTPException(status_code=400, detail="Invalid tile filename")
    from app.services.livetiming_fetcher import livetiming_fetcher
    session_dir = livetiming_fetcher.find_cached_session_path(session)
    if session_dir is None:
        return Response(status_code=204)
    path = Path(session_dir) / "weather" / file
    if not path.exists():
        return Response(status_code=204)
    return FileResponse(
        path, media_type="image/svg+xml",
        headers={"Cache-Control": "public, no-cache"},
    )


@router.get("/weather/radar/contours/preview")
def radar_contours_preview(
    session: str = Query(..., description="Session cache key, e.g. 2026_12_Zandvoort_Race"),
    band: str = Query(..., description="Single band name to render, e.g. trace/mist/light/"
                                        "moderate/heavy/very-heavy"),
    layer: str = Query(_DEFAULT_RADAR_LAYER, description="Radar layer"),
    t: Optional[int] = Query(None, description="Same semantics as /weather/radar/contours"),
    tile: Optional[float] = Query(None, description="Override BAND_STYLE[band]['tile']"),
    drop_w: Optional[float] = Query(None, description="Override BAND_STYLE[band]['drop_w']"),
    drop_h: Optional[float] = Query(None, description="Override BAND_STYLE[band]['drop_h']"),
    stroke: Optional[float] = Query(None, description="Override BAND_STYLE[band]['stroke']"),
    density: Optional[int] = Query(None, description="Override BAND_STYLE[band]['density']"),
    fall_ms: Optional[int] = Query(None, description="Override BAND_STYLE[band]['fall_ms']"),
):
    """Radar contours preview."""
    if layer not in LAYERS:
        raise HTTPException(status_code=400, detail=f"Unknown layer; use one of {LAYERS}")
    import json as _json
    from app.services.livetiming_fetcher import livetiming_fetcher
    from app.services.weather_radar import cached_contours_at, latest_contours
    from app.services import weather_contours as wc

    if band not in wc.BAND_STYLE:
        raise HTTPException(status_code=400,
                             detail=f"Unknown band; use one of {tuple(wc.BAND_STYLE)}")

    session_dir = livetiming_fetcher.find_cached_session_path(session)
    if session_dir is None:
        return Response(status_code=204)
    if t is not None:
        target = datetime.fromtimestamp(t / 1000.0, tz=timezone.utc)
        path = cached_contours_at(session_dir, layer, target)
    else:
        path = latest_contours(session_dir, layer)
    if path is None:
        return Response(status_code=204)
    try:
        payload = _json.loads(path.read_text())
    except (OSError, ValueError):
        return Response(status_code=204)

    pivot, clip, raw_units_per_meter = _resolve_track_geom(session_dir)
    if not pivot or not raw_units_per_meter:
        return Response(status_code=204)

    single_band_payload = dict(payload)
    single_band_payload["bands"] = [b for b in payload.get("bands", []) if b.get("name") == band]

    original_style = wc.BAND_STYLE[band]
    overridden_style = dict(original_style)
    for key, val in (("tile", tile), ("drop_w", drop_w), ("drop_h", drop_h),
                      ("stroke", stroke), ("density", density), ("fall_ms", fall_ms)):
        if val is not None:
            overridden_style[key] = val
    wc.BAND_STYLE[band] = overridden_style
    try:
        svg = wc.contours_to_track_svg(single_band_payload, pivot, raw_units_per_meter, clip,
                                       north_heading_deg=_north_heading(session_dir),
                                       display_side=_display_side(session_dir),
                                       fall_rotation_deg=_fall_rotation(session_dir))
    finally:
        wc.BAND_STYLE[band] = original_style

    return JSONResponse(
        {"svg": svg, "band": band, "params_used": overridden_style,
         "alert": payload.get("alert")},
        headers={"Cache-Control": "no-store", "X-Tile-Id": path.stem},
    )


@router.get("/weather/forecast")
def weather_forecast(
    session: str = Query(..., description="Session cache key, e.g. 2026_1287_Barcelona_11307_Race"),
):
    """Weather forecast."""
    import json as _json
    from app.services.livetiming_fetcher import livetiming_fetcher
    from app.services.weather_forecast import FORECAST_FILE
    session_dir = livetiming_fetcher.find_cached_session_path(session)
    if session_dir is None:
        return Response(status_code=204)
    fp = session_dir / FORECAST_FILE
    if not fp.exists():
        return Response(status_code=204)
    snaps = []
    try:
        for line in fp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                snaps.append(_json.loads(line))
    except (OSError, ValueError):
        return Response(status_code=204)
    if not snaps:
        return Response(status_code=204)
    return {"snapshots": snaps}


@router.get("/weather/radar/status")
def radar_status():
    """Radar status."""
    return {
        "active": radar_capture.active,
        "session_dir": radar_capture.active_key,
    }




