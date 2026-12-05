"""Weather radar."""

import asyncio
import io
import json
import logging
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
import numpy as np
from PIL import Image

from app import settings
from app.config import DATA_DIR
from app.services import event_key_service
from app.services.rainviewer_colors import UNIVERSAL_BLUE

logger = logging.getLogger(__name__)

CACHE_DIR = DATA_DIR / "weather_radar_cache"
LAYERS = ("precipitationIntensity",)
TILE_EXT = "png"

RAINVIEWER_FRAMES_URL = "https://api.rainviewer.com/public/weather-maps.json"
RAINVIEWER_COLOR_SCHEME = 2
RAINVIEWER_TILE_PX = 512
RAINVIEWER_ZOOM = 7
CROP_SIDE_M = 100_000.0
FALLBACK_BULLSEYE_M = 1500.0
MAX_WINDOW_KM = 100
NO_RAIN_DBZ = -20
FRAME_STEP_S = 600
DEFAULT_PAST_FRAMES = 7
POLL_INTERVAL_S = 60.0
FETCH_RETRY_S = 15.0
MAX_FETCH_ATTEMPTS = 5
MINI_WINDOW_M = 40_000
SNAPSHOTS_FILE = "weather_radar_snapshots.jsonl"
STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
ISO_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
WEB_MERCATOR_M_PER_PX_Z0 = 156543.03392


def _past_frame_count() -> int:
    """Past frame count."""
    val = settings.get("weather.radar.pastFrames", DEFAULT_PAST_FRAMES)
    try:
        n = int(val) if val is not None else DEFAULT_PAST_FRAMES
    except (TypeError, ValueError):
        return DEFAULT_PAST_FRAMES
    return n if n >= 1 else DEFAULT_PAST_FRAMES


def _dbz_rain_min() -> int:
    """Dbz rain min."""
    val = settings.get("weather.radar.dbzRainMin", 7)
    try:
        return int(val) if val is not None else 7
    except (TypeError, ValueError):
        return 7


BLUE_RAMP_DBZ = (7,   20,  35,  50,  65)
BLUE_RAMP_R = (214, 122, 40,  10,  3)
BLUE_RAMP_G = (234, 184, 110, 58,  28)
BLUE_RAMP_B = (255, 245, 210, 140, 85)
BLUE_RAMP_A = (140, 200, 235, 255, 255)

def track_coord(session_dir) -> Optional[tuple[float, float]]:
    """Track coord."""
    if session_dir is None:
        return None
    coord = event_key_service.event_coordinates(Path(session_dir).parent)
    if coord is None:
        logger.warning("No circuit coordinates for %s", session_dir)
    return coord


def meters_per_pixel(lat: float) -> float:
    return (WEB_MERCATOR_M_PER_PX_Z0 * math.cos(math.radians(lat))
            / 2 ** RAINVIEWER_ZOOM / (RAINVIEWER_TILE_PX / 256))


def crop_px(lat: float) -> int:
    return max(1, min(RAINVIEWER_TILE_PX, round(CROP_SIDE_M / meters_per_pixel(lat))))


def frame_geometry(lat: float) -> dict:
    return {
        "zoom": RAINVIEWER_ZOOM,
        "tiles": 1,
        "width_m": CROP_SIDE_M,
        "height_m": CROP_SIDE_M,
        "raster_px": crop_px(lat),
        "circuit_frac_x": 0.5,
        "circuit_frac_y": 0.5,
        "max_window_km": MAX_WINDOW_KM,
    }


def track_bullseye_m(session_dir) -> float:
    try:
        meta = json.loads((Path(session_dir).parent / "trackMetadata.json").read_text())
        pts = np.asarray(meta["centreline_points_pdf"], dtype=float)
        to_m = float(meta["svg_to_meters"])
        side = min(np.ptp(pts[:, 0]), np.ptp(pts[:, 1])) * to_m
        return float(side / 2.0) if side > 0 else FALLBACK_BULLSEYE_M
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return FALLBACK_BULLSEYE_M


_color_table_cache: dict = {}


def _color_table():
    if not _color_table_cache:
        exact, rgb, dbz = {}, [], []
        for hexv, d in UNIVERSAL_BLUE:
            v = int(hexv, 16)
            exact[v] = d
            rgb.append(((v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255))
            dbz.append(d)
        _color_table_cache.update(
            exact=exact, rgb=np.array(rgb, dtype=np.int32), dbz=np.array(dbz, dtype=np.int16))
    return _color_table_cache


def rainviewer_dbz(rgba: np.ndarray) -> np.ndarray:
    """Rainviewer dbz."""
    table = _color_table()
    arr = np.asarray(rgba, dtype=np.uint8)
    packed = ((arr[..., 0].astype(np.uint32) << 24) | (arr[..., 1].astype(np.uint32) << 16)
              | (arr[..., 2].astype(np.uint32) << 8) | arr[..., 3].astype(np.uint32))
    uniq, inverse = np.unique(packed.ravel(), return_inverse=True)
    values = np.empty(len(uniq), dtype=np.int16)
    for i, raw in enumerate(uniq):
        v = int(raw)
        if v & 0xFF == 0:
            values[i] = NO_RAIN_DBZ
            continue
        d = table["exact"].get(v)
        if d is None:
            probe = np.array([(v >> 24) & 255, (v >> 16) & 255, (v >> 8) & 255], dtype=np.int32)
            d = int(table["dbz"][int(np.argmin(((table["rgb"] - probe) ** 2).sum(axis=1)))])
        values[i] = d
    return values[inverse].reshape(packed.shape)


def dbz_to_red(dbz: np.ndarray) -> np.ndarray:
    return np.clip(np.asarray(dbz, dtype=np.int16) + 32, 0, 127).astype(np.uint8)


def crop_center(arr: np.ndarray, size: int) -> np.ndarray:
    h, w = arr.shape[:2]
    y0, x0 = (h - size) // 2, (w - size) // 2
    return arr[y0:y0 + size, x0:x0 + size]


def rgba_to_red(rgba: np.ndarray) -> np.ndarray:
    return dbz_to_red(rainviewer_dbz(rgba))


def rgba_png(rgba: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(np.ascontiguousarray(rgba, dtype=np.uint8), "RGBA").save(buf, format="PNG")
    return buf.getvalue()


def rainviewer_tile_crop(png: bytes, size: int) -> np.ndarray:
    return crop_center(np.asarray(Image.open(io.BytesIO(png)).convert("RGBA")), size)

def _weather_dir(session_dir) -> Path:
    return Path(session_dir) / "weather"


def list_cached_tiles(session_dir, layer: str) -> list[Path]:
    d = _weather_dir(session_dir)
    if not d.exists():
        return []
    return sorted(d.glob(f"*_{layer}.{TILE_EXT}"))


def has_cached_weather(session_dir) -> bool:
    d = _weather_dir(session_dir)
    return d.exists() and any(d.glob(f"*.{TILE_EXT}"))


def latest_cached_tile(session_dir, layer: str) -> Optional[Path]:
    tiles = list_cached_tiles(session_dir, layer)
    return tiles[-1] if tiles else None


def cached_tile_at(session_dir, layer: str, target_utc: datetime) -> Optional[Path]:
    tiles = list_cached_tiles(session_dir, layer)
    best, best_ts = None, None
    for t in tiles:
        stem = t.stem.split("_", 1)[0]
        try:
            ts = datetime.strptime(stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if ts <= target_utc and (best_ts is None or ts > best_ts):
            best, best_ts = t, ts
    return best


def _render_blue(red: np.ndarray) -> bytes:
    """Render blue."""
    dbz = (red & 0x7F).astype(np.int16) - 32
    r = np.interp(dbz, BLUE_RAMP_DBZ, BLUE_RAMP_R)
    g = np.interp(dbz, BLUE_RAMP_DBZ, BLUE_RAMP_G)
    b = np.interp(dbz, BLUE_RAMP_DBZ, BLUE_RAMP_B)
    a = np.interp(dbz, BLUE_RAMP_DBZ, BLUE_RAMP_A)
    a = np.where(dbz >= _dbz_rain_min(), a, 0)
    rgba = np.dstack([r, g, b, a]).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, format="PNG")
    return buf.getvalue()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20.0)



_frame_list: dict = {"host": None, "frames": []}


def reset_frame_list() -> None:
    _frame_list["host"] = None
    _frame_list["frames"] = []


def listed_frame_times() -> list[int]:
    return [f["time"] for f in _frame_list["frames"]]


async def _load_frame_list(client) -> list[dict]:
    rs = await client.get(RAINVIEWER_FRAMES_URL)
    rs.raise_for_status()
    body = rs.json()
    frames = sorted(({"time": int(f["time"]), "path": str(f["path"])}
                     for f in body["radar"]["past"]), key=lambda f: f["time"])
    _frame_list["host"] = str(body["host"]).rstrip("/")
    _frame_list["frames"] = frames
    return frames


async def poll_snapshot(session_dir=None) -> Optional[int]:
    try:
        async with _new_client() as client:
            frames = await _load_frame_list(client)
    except httpx.HTTPStatusError as e:
        logger.warning("Rainviewer frame list failed (%s)", e.response.status_code)
        return None
    except (httpx.RequestError, ValueError, KeyError, TypeError) as e:
        logger.warning("Rainviewer frame list error: %s", e)
        return None
    return frames[-1]["time"] if frames else None


def _tile_url(path: str, lat: float, lng: float) -> str:
    return (f"{_frame_list['host']}{path}/{RAINVIEWER_TILE_PX}/{RAINVIEWER_ZOOM}/"
            f"{lat:.6f}/{lng:.6f}/{RAINVIEWER_COLOR_SCHEME}/0_0.png")


async def fetch_composite(session_dir, snapshot: Optional[int] = None
                          ) -> Optional[tuple[np.ndarray, dict]]:
    loc = track_coord(session_dir)
    if not loc:
        logger.warning("No radar coords for session %r; skipping", session_dir)
        return None
    lat, lng = loc
    try:
        async with _new_client() as client:
            frame = next((f for f in _frame_list["frames"] if f["time"] == snapshot), None)
            if snapshot is None or frame is None or not _frame_list["host"]:
                frames = await _load_frame_list(client)
                if snapshot is None and frames:
                    snapshot = frames[-1]["time"]
                frame = next((f for f in frames if f["time"] == snapshot), None)
            if frame is None:
                logger.info("Rainviewer frame %s not listed", snapshot)
                return None
            rt = await client.get(_tile_url(frame["path"], lat, lng))
            rt.raise_for_status()
            rgba = rainviewer_tile_crop(rt.content, crop_px(lat))
    except httpx.HTTPStatusError as e:
        logger.warning("Rainviewer fetch failed (%s)", e.response.status_code)
        return None
    except (httpx.RequestError, ValueError, KeyError, TypeError, OSError) as e:
        logger.warning("Rainviewer request error: %s", e)
        return None
    geo = frame_geometry(lat)
    geo["snapshot"] = snapshot
    geo["bullseye_m"] = track_bullseye_m(session_dir)
    geo["_png"] = rgba_png(rgba)
    return rgba_to_red(rgba), geo

def rain_mask(red: np.ndarray) -> np.ndarray:
    from app.services import weather_contours as wc
    return wc.dbz_from_red(red) > wc.BAND_LEVELS[0]


def mini_radar_visible(red: np.ndarray, geometry: dict,
                       window_m: float = MINI_WINDOW_M) -> bool:
    mask = rain_mask(red)
    h, w = mask.shape
    half = window_m / 2.0 / (geometry["width_m"] / w)
    cx = geometry["circuit_frac_x"] * w
    cy = geometry["circuit_frac_y"] * h
    x0, x1 = max(0, int(math.floor(cx - half))), min(w, int(math.ceil(cx + half)))
    y0, y1 = max(0, int(math.floor(cy - half))), min(h, int(math.ceil(cy + half)))
    if x1 <= x0 or y1 <= y0:
        return False
    return bool(mask[y0:y1, x0:x1].any())


def raw_dbz_png(red: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(red.astype(np.uint8), "L").save(buf, format="PNG")
    return buf.getvalue()


def _latest_wind_direction_deg(session_dir: Path) -> Optional[float]:
    """Latest wind direction deg."""
    from app.processing.database import transient_db_path
    db_path = transient_db_path(Path(session_dir))
    if not db_path.exists():
        return None
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            row = conn.execute(
                "SELECT data FROM messages WHERE topic = 'weatherData' "
                "ORDER BY offset_ms DESC LIMIT 1").fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    if not row:
        return None
    try:
        wind = json.loads(row[0]).get("windDirection")
        return float(wind) if wind is not None else None
    except (ValueError, TypeError):
        return None


def save_tile(session_dir, fetched_at: datetime, layer: str, data: bytes) -> Path:
    d = _weather_dir(session_dir)
    d.mkdir(parents=True, exist_ok=True)
    iso = fetched_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = d / f"{iso}_{layer}.{TILE_EXT}"
    out.write_bytes(data)
    return out


def save_contours(session_dir, fetched_at: datetime, layer: str, payload: dict) -> Path:
    d = _weather_dir(session_dir)
    d.mkdir(parents=True, exist_ok=True)
    iso = fetched_at.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = d / f"{iso}_{layer}.json"
    out.write_text(json.dumps(payload))
    return out


def cached_contours_at(session_dir, layer: str,
                       target_utc: datetime) -> Optional[Path]:
    d = _weather_dir(session_dir)
    if not d.exists():
        return None
    best, best_ts = None, None
    for f in d.glob(f"*_{layer}.json"):
        stem = f.stem.split("_", 1)[0]
        try:
            ts = datetime.strptime(stem, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if ts <= target_utc and (best_ts is None or ts > best_ts):
            best, best_ts = f, ts
    return best


def latest_contours(session_dir, layer: str) -> Optional[Path]:
    d = _weather_dir(session_dir)
    if not d.exists():
        return None
    files = sorted(d.glob(f"*_{layer}.json"))
    return files[-1] if files else None


def _stamp(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime(STAMP_FORMAT)


def _iso(ts: datetime) -> str:
    return ts.astimezone(timezone.utc).strftime(ISO_FORMAT)


def _parse_iso(raw: str) -> Optional[datetime]:
    try:
        return datetime.strptime(raw, ISO_FORMAT).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def snapshots_path(session_dir) -> Path:
    return Path(session_dir) / SNAPSHOTS_FILE


def read_snapshot_records(session_dir) -> list[dict]:
    path = snapshots_path(session_dir)
    if not path.is_file():
        return []
    out = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    for line in lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("snapshot") is not None:
            out.append(rec)
    return out


def append_snapshot_record(session_dir, record: dict) -> None:
    try:
        with open(snapshots_path(session_dir), "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except OSError as e:
        logger.error("radar snapshot record write failed: %s", e)


def last_recorded_snapshot(session_dir) -> Optional[int]:
    recs = read_snapshot_records(session_dir)
    try:
        return max(int(r["snapshot"]) for r in recs) if recs else None
    except (TypeError, ValueError):
        return None


def session_id_for(session_dir) -> str:
    p = Path(session_dir)
    return f"{p.parent.parent.name}_{p.parent.name}_{p.name}"


def frame_url(session_dir, file: str) -> str:
    from urllib.parse import quote
    return (f"/api/v1/weather/radar/frame?session={quote(session_id_for(session_dir), safe='')}"
            f"&file={quote(file, safe='')}")


HIDE_AFTER_CLEAR_S = 1800


def radar_visibility(previous_visible: bool, tile_rain_now: bool, tile_rain_past_30min: bool,
                     om_raining_now: bool, om_max_prob_next_hour: float) -> bool:
    if tile_rain_now or om_max_prob_next_hour > 0:
        return True
    if not tile_rain_past_30min and not om_raining_now and om_max_prob_next_hour == 0:
        return False
    return bool(previous_visible)


def _previous_visible(records: list[dict], sid: int) -> bool:
    earlier = [r for r in records if isinstance(r.get("snapshot"), int) and r["snapshot"] < sid]
    if not earlier:
        return False
    return bool(max(earlier, key=lambda r: r["snapshot"]).get("mini_visible"))


def _tile_rain_past_30min(records: list[dict], sid: int) -> bool:
    for r in records:
        snap = r.get("snapshot")
        if isinstance(snap, int) and 0 < sid - snap <= HIDE_AFTER_CLEAR_S and not r.get("clear"):
            return True
    return False


def compute_visibility(records: list[dict], sid: int, raining: bool, now: datetime) -> bool:
    from app.services import weather_forecast as wf
    om = wf.forecast_capture.latest
    return radar_visibility(
        _previous_visible(records, sid), raining, _tile_rain_past_30min(records, sid),
        wf.om_rain_now(om, now), wf.om_max_probability_next_hour(om, now))


def transparent_png(side: int) -> bytes:
    return rgba_png(np.zeros((side, side, 4), dtype=np.uint8))


TRACK_RAIN_MIN_N = 8
TRACK_RAIN_MARGIN_PX = 4
RAIN_MIN_DBZ = -10
_unresolved_logged: set = set()


def track_rain_n(display_tile_m: float, m_per_px: float) -> int:
    return max(TRACK_RAIN_MIN_N,
               math.ceil(math.sqrt(2.0) * display_tile_m / m_per_px) + TRACK_RAIN_MARGIN_PX)


def track_raw_geometry(session_dir) -> dict | None:
    from app.services import weather_contours as wc
    try:
        pivot, clip, rupm = wc.resolve_rain_geom(session_dir)
        if not pivot or not clip or not rupm:
            raise ValueError("track geometry unresolved")
        side = wc.resolve_display_side(session_dir) or (clip[2] - clip[0])
        return {"center_raw": [float(pivot[0]), float(pivot[1])],
                "raw_units_per_meter": float(rupm),
                "north_heading_deg": float(wc.resolve_north_heading(session_dir)),
                "display_side": float(side),
                "clip": [float(c) for c in clip]}
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError):
        key = str(session_dir)
        if key not in _unresolved_logged:
            _unresolved_logged.add(key)
            logger.warning("Track geometry not resolvable for %s; no trackRain", session_dir)
        return None


def track_rain_grid(dbz: np.ndarray, fx0: float, fy0: float, n: int) -> list:
    h, w = dbz.shape
    offs = np.arange(n) - (n - 1) / 2.0
    cols = np.floor(fx0 + offs + 0.5).astype(int)
    rows = np.floor(fy0 + offs + 0.5).astype(int)
    col_ok = (cols >= 0) & (cols < w)
    row_ok = (rows >= 0) & (rows < h)
    vals = np.asarray(dbz, dtype=float)[np.ix_(np.clip(rows, 0, h - 1), np.clip(cols, 0, w - 1))]
    ok = row_ok[:, None] & col_ok[None, :] & np.isfinite(vals)
    rounded = np.rint(np.where(ok, vals, 0.0)).astype(int)
    ok &= rounded >= RAIN_MIN_DBZ
    return [[int(rounded[r, c]) if ok[r, c] else None for c in range(n)] for r in range(n)]


def track_rain_has_visible_cell(grid: list, n: int, m_per_px: float, track_raw: dict) -> bool:
    cells = [(r, c) for r, row in enumerate(grid) for c, v in enumerate(row) if v is not None]
    if not cells:
        return False
    rows = np.array([r for r, _ in cells], dtype=float)
    cols = np.array([c for _, c in cells], dtype=float)
    h = math.radians(track_raw["north_heading_deg"])
    rupm = track_raw["raw_units_per_meter"]
    east = (cols - (n - 1) / 2.0) * m_per_px
    north = -(rows - (n - 1) / 2.0) * m_per_px
    x = track_raw["center_raw"][0] + (east * math.cos(h) + north * math.sin(h)) * rupm
    y = track_raw["center_raw"][1] + (-east * math.sin(h) + north * math.cos(h)) * rupm
    reach = m_per_px * rupm * (abs(math.cos(h)) + abs(math.sin(h)))
    x0, y0, x1, y1 = track_raw["clip"]
    eps = 1e-9 * max(1.0, reach)
    inside = (x >= x0 - reach - eps) & (x <= x1 + reach + eps) \
        & (y >= y0 - reach - eps) & (y <= y1 + reach + eps)
    return bool(inside.any())


def build_track_rain(dbz: np.ndarray, geo: dict, track_raw: dict | None) -> dict | None:
    if not track_raw:
        return None
    raster_px = dbz.shape[1]
    m_per_px = float(geo["width_m"]) / raster_px
    rupm = track_raw["raw_units_per_meter"]
    n = track_rain_n(track_raw["display_side"] / rupm, m_per_px)
    grid = track_rain_grid(dbz, geo["circuit_frac_x"] * raster_px,
                           geo["circuit_frac_y"] * dbz.shape[0], n)
    if not track_rain_has_visible_cell(grid, n, m_per_px, track_raw):
        return None
    return {"grid": grid, "n": n, "m_per_px": m_per_px,
            "center_raw": list(track_raw["center_raw"]),
            "raw_units_per_meter": rupm,
            "north_heading_deg": track_raw["north_heading_deg"],
            "display_side": track_raw["display_side"],
            "clip": list(track_raw["clip"])}


def red_from_frame_file(path) -> np.ndarray | None:
    try:
        img = Image.open(path)
        if img.mode == "L":
            return np.asarray(img)
        return rgba_to_red(np.asarray(img.convert("RGBA")))
    except (OSError, ValueError):
        return None


def rebuild_track_rain(session_dir, rec: dict) -> dict | None:
    from app.services import weather_contours as wc
    geo = rec.get("geometry") or {}
    if rec.get("clear") or not rec.get("file") or session_dir is None \
            or not all(k in geo for k in ("width_m", "circuit_frac_x", "circuit_frac_y")):
        return None
    red = red_from_frame_file(_weather_dir(session_dir) / rec["file"])
    if red is None:
        return None
    track_raw = rec["track_raw"] if "track_raw" in rec else track_raw_geometry(session_dir)
    return build_track_rain(wc.dbz_from_red(red), geo, track_raw)


def tile_message(records: list[dict], idx: int, session_dir=None) -> dict:
    rec = records[idx]
    base = {"layer": LAYERS[0], "snapshot": rec.get("snapshot"),
            "valid_time": rec.get("valid_time")}
    if rec.get("clear") and not rec.get("mini_visible"):
        return {"file": None, "clear": True, **base, "alert": {"rain": False},
                "miniRadar": {"visible": False, "frames": []}}
    now_valid = _parse_iso(rec.get("valid_time"))
    past_window_s = (_past_frame_count() - 1) * FRAME_STEP_S + 300
    frames = []
    for prev in records[:idx]:
        pv = _parse_iso(prev.get("valid_time"))
        if (prev.get("clear") and not prev.get("mini_visible")) or not prev.get("file") \
                or pv is None or now_valid is None:
            continue
        gap = (now_valid - pv).total_seconds()
        if 0 < gap <= past_window_s:
            frames.append({"file": prev["file"], "valid_time": prev["valid_time"],
                           "kind": "past", "offset_min": -round(gap / 60)})
    if rec.get("file"):
        frames.append({"file": rec.get("file"), "valid_time": rec.get("valid_time"),
                       "kind": "now", "offset_min": 0})
    for fc in rec.get("forecast") or []:
        frames.append({"file": fc["file"], "valid_time": fc["valid_time"],
                       "kind": "fcst", "offset_min": fc["offset_min"]})
    if session_dir is not None:
        for fr in frames:
            fr["url"] = frame_url(session_dir, fr["file"])
    geo = rec.get("geometry") or {}
    visible = bool(rec.get("mini_visible"))
    clear = bool(rec.get("clear"))
    track_rain = rec["track_rain"] if "track_rain" in rec else rebuild_track_rain(session_dir, rec)
    msg = {
        "file": rec.get("svg") or rec.get("file"), **base, "offset_min": 0,
        "alert": {"rain": False} if clear else rec.get("alert", {}),
        "miniRadar": {
            "visible": visible,
            "frames": frames,
            "geometry": {k: geo.get(k) for k in
                         ("width_m", "raster_px", "circuit_frac_x", "circuit_frac_y", "zoom")
                         + tuple(k for k in ("bullseye_m", "max_window_km") if geo.get(k) is not None)},
        },
    }
    if track_rain and not clear:
        msg["trackRain"] = track_rain
    return msg


def latest_snapshot_record(session_dir, target_utc: Optional[datetime] = None) -> Optional[dict]:
    best, best_ts = None, None
    for rec in read_snapshot_records(session_dir):
        ts = _parse_iso(rec.get("fetched_at"))
        if ts is None or (target_utc is not None and ts > target_utc):
            continue
        if best_ts is None or ts >= best_ts:
            best, best_ts = rec, ts
    return best


READY_WAIT_TIMEOUT_S = 120.0
READY_POLL_INTERVAL_S = 1.0
WINDOW_MS = 1000


def weather_row_exists(db, topic: str, low_ms: int, high_ms: int) -> bool:
    if topic == "weatherRadarExtent":
        row = db._conn.execute(
            "SELECT 1 FROM messages WHERE topic = ? LIMIT 1", (topic,)).fetchone()
    else:
        row = db._conn.execute(
            "SELECT 1 FROM messages WHERE topic = ? AND offset_ms BETWEEN ? AND ? LIMIT 1",
            (topic, low_ms, high_ms)).fetchone()
    return row is not None


def read_start_time(session_dir) -> Optional[datetime]:
    from app.processing.database import SessionDatabase, transient_db_path
    db_path = transient_db_path(Path(session_dir))
    if not db_path.exists():
        return None
    db = SessionDatabase(session_dir, db_path=db_path)
    try:
        db.open()
        raw = db.get_meta("start_time")
        return datetime.fromisoformat(raw) if raw else None
    except (sqlite3.Error, ValueError):
        return None
    finally:
        db.close()


async def wait_for_start_time(session_dir, timeout_s: float, interval_s: float) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while True:
        if await asyncio.to_thread(read_start_time, session_dir) is not None:
            return True
        if loop.time() >= deadline:
            return False
        await asyncio.sleep(interval_s)


def _emit_radar_updated(session_dir, fetched_at: datetime) -> None:
    """Emit radar updated."""
    from app.processing.database import SessionDatabase, transient_db_path
    db_path = transient_db_path(Path(session_dir))
    if not db_path.exists():
        return
    db = SessionDatabase(session_dir, db_path=db_path)
    try:
        db.open()
        start_raw = db.get_meta("start_time")
        if not start_raw:
            return
        start_time = datetime.fromisoformat(start_raw)
        offset_ms = int((fetched_at - start_time).total_seconds() * 1000)
        if weather_row_exists(db, "weatherRadarUpdated", offset_ms - WINDOW_MS, offset_ms):
            return
        db.save_messages([
            (offset_ms, "weatherRadarUpdated", json.dumps({"layer": LAYERS[0]})),
        ])
    except sqlite3.Error:
        logger.warning("Failed to emit weatherRadarUpdated for %s", session_dir)
    finally:
        db.close()


def _emit_weather_alert(session_dir, fetched_at: datetime, alert: dict) -> None:
    """Emit weather alert."""
    from app.processing.database import SessionDatabase, transient_db_path
    from app.services.weather_contours import alert_message
    db_path = transient_db_path(Path(session_dir))
    if not db_path.exists():
        return
    message = alert_message(alert)
    db = SessionDatabase(session_dir, db_path=db_path)
    try:
        db.open()
        start_raw = db.get_meta("start_time")
        if not start_raw:
            return
        start_time = datetime.fromisoformat(start_raw)
        offset_ms = int((fetched_at - start_time).total_seconds() * 1000)
        if weather_row_exists(db, "weatherAlert", offset_ms - WINDOW_MS, offset_ms):
            return
        db.save_messages([
            (offset_ms, "weatherAlert",
             json.dumps({"type": "rain", "message": message})),
        ])
    except sqlite3.Error:
        logger.warning("Failed to emit weatherAlert for %s", session_dir)
    finally:
        db.close()


def _emit_weather_tile(session_dir, fetched_at: datetime, filename: Optional[str], alert: dict,
                       payload: Optional[dict] = None) -> None:
    """Emit weather tile."""
    from app.processing.database import SessionDatabase, transient_db_path
    db_path = transient_db_path(Path(session_dir))
    if not db_path.exists():
        return
    db = SessionDatabase(session_dir, db_path=db_path)
    try:
        db.open()
        start_raw = db.get_meta("start_time")
        if not start_raw:
            return
        start_time = datetime.fromisoformat(start_raw)
        offset_ms = int((fetched_at - start_time).total_seconds() * 1000)
        if weather_row_exists(db, "weatherTiles", offset_ms - WINDOW_MS, offset_ms):
            return
        db.save_messages([
            (offset_ms, "weatherTiles",
             json.dumps(payload if payload is not None
                        else {"file": filename, "layer": LAYERS[0], "alert": alert})),
        ])
    except sqlite3.Error:
        logger.warning("Failed to emit weatherTiles for %s", session_dir)
    finally:
        db.close()


def _emit_weather_extent(session_dir, fetched_at: datetime, extent: dict) -> bool:
    """Emit weather extent."""
    from app.processing.database import SessionDatabase, transient_db_path
    db_path = transient_db_path(Path(session_dir))
    if not db_path.exists():
        return False
    db = SessionDatabase(session_dir, db_path=db_path)
    try:
        db.open()
        start_raw = db.get_meta("start_time")
        if not start_raw:
            return False
        start_time = datetime.fromisoformat(start_raw)
        offset_ms = int((fetched_at - start_time).total_seconds() * 1000)
        if weather_row_exists(db, "weatherRadarExtent", offset_ms, offset_ms):
            return True
        db.save_messages([
            (offset_ms, "weatherRadarExtent", json.dumps(extent)),
        ])
        return True
    except sqlite3.Error:
        logger.warning("Failed to emit weatherRadarExtent for %s", session_dir)
        return False
    finally:
        db.close()


_BASE_GEO = ("zoom", "tiles", "width_m", "height_m", "raster_px",
             "circuit_frac_x", "circuit_frac_y")


def _stored_geometry(geo: dict) -> dict:
    return {k: geo.get(k) for k in ("zoom", "tiles", "width_m", "height_m", "raster_px",
                                    "circuit_frac_x", "circuit_frac_y", "bullseye_m",
                                    "max_window_km") if k in geo or k in _BASE_GEO}



class WeatherRadarCapture:
    def __init__(self):
        self._task: Optional[asyncio.Task] = None
        self._active_key: Optional[str] = None
        self._session_dir: Optional[Path] = None
        self._meeting_name: Optional[str] = None
        self._stop_at: Optional[datetime] = None
        self._extent_emitted_for: Optional[str] = None

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def active_key(self) -> Optional[str]:
        return self._active_key

    def start(self, session_dir, meeting_name: str,
              stop_at: Optional[datetime] = None) -> None:
        key = str(session_dir)
        if self.active and self._active_key == key:
            if stop_at is not None:
                self._stop_at = stop_at
            return
        if self.active:
            logger.info("Switching radar capture to %s (was %s)",
                        key, self._active_key)
            self._cancel()
        self._active_key = key
        self._session_dir = Path(session_dir)
        self._meeting_name = meeting_name
        self._stop_at = stop_at
        self._extent_emitted_for = None
        reset_frame_list()
        self._task = asyncio.create_task(self._loop())
        logger.info("Radar capture started for %s -> %s%s",
                    meeting_name, key,
                    f" (stop at {stop_at.isoformat()})" if stop_at else "")

    def stop(self) -> None:
        if self.active:
            logger.info("Radar capture stopping for %s", self._active_key)
        self._cancel()
        self._reset_state()

    def schedule_stop(self, when: datetime) -> None:
        if self.active:
            self._stop_at = when
            logger.info("Radar capture stop scheduled for %s", when.isoformat())

    def _cancel(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    def _maybe_emit_extent(self, now: datetime) -> None:
        if self._extent_emitted_for == self._active_key:
            return
        loc = track_coord(self._session_dir)
        if not loc:
            return
        lat, lng = loc
        geo = frame_geometry(lat)
        extent = {
            "lat": lat,
            "lng": lng,
            "tile_zoom": geo["zoom"],
            "composite_tiles": geo["tiles"],
            "tile_width_m": geo["width_m"],
            "tile_height_m": geo["height_m"],
            "circuit_frac_x": geo["circuit_frac_x"],
            "circuit_frac_y": geo["circuit_frac_y"],
        }
        from app.processing.database import transient_db_path
        if not transient_db_path(Path(self._session_dir)).exists():
            return
        if _emit_weather_extent(self._session_dir, now, extent):
            self._extent_emitted_for = self._active_key

    def _reset_state(self) -> None:
        self._active_key = None
        self._session_dir = None
        self._meeting_name = None
        self._stop_at = None
        self._extent_emitted_for = None

    def _stop_due(self) -> bool:
        return bool(self._stop_at and _now() >= self._stop_at)

    async def _await_new_snapshot(self, last_seen: Optional[int]) -> Optional[int]:
        while True:
            if self._stop_due():
                return None
            await asyncio.sleep(POLL_INTERVAL_S)
            if self._stop_due():
                return None
            sid = await poll_snapshot(self._session_dir)
            if sid is not None and (last_seen is None or sid > last_seen):
                return sid

    def _backfill_times(self, sid: int, last_seen: Optional[int]) -> list[int]:
        recorded = {r.get("snapshot") for r in read_snapshot_records(self._session_dir)}
        floor = sid - (_past_frame_count() - 1) * FRAME_STEP_S
        return [t for t in listed_frame_times()
                if floor <= t < sid and t not in recorded
                and (last_seen is None or t > last_seen)]

    async def _backfill(self, sid: int, last_seen: Optional[int]) -> None:
        for t in self._backfill_times(sid, last_seen):
            if self._stop_due():
                return
            first_fetch = _now()
            result = await fetch_composite(self._session_dir, snapshot=t)
            if result:
                await self._handle_snapshot(t, first_fetch, result[0], result[1], emit=False)

    async def _handle_snapshot(self, sid: int, first_fetch: datetime,
                               red: np.ndarray, geo: dict, emit: bool = True) -> None:
        from app.services import weather_contours as wc
        sdir = self._session_dir
        geo = dict(geo)
        stored_png = geo.pop("_png", None)
        valid = datetime.fromtimestamp(sid, tz=timezone.utc)
        raining = bool(rain_mask(red).any())
        record = {"snapshot": sid, "valid_time": _iso(valid), "offset_s": 0,
                  "fetched_at": _iso(first_fetch), "clear": not raining,
                  "geometry": _stored_geometry(geo)}
        if not emit:
            record["backfill"] = True
        contours = None
        visible = compute_visibility(read_snapshot_records(sdir), sid, raining,
                                     first_fetch if emit else valid)
        if raining:
            wind_deg = _latest_wind_direction_deg(sdir)
            contours = wc.build_contour_json(
                red, geo, wind_deg, alert_track=wc.resolve_alert_track(sdir, geo))
            contours.update({"snapshot": sid, "valid_time": record["valid_time"],
                             "offset_s": 0, "fetched_at": record["fetched_at"]})
            save_tile(sdir, valid, LAYERS[0], stored_png or raw_dbz_png(red))
            save_contours(sdir, valid, LAYERS[0], contours)
            record.update({"file": f"{_stamp(valid)}_{LAYERS[0]}.{TILE_EXT}", "svg": None,
                           "alert": contours.get("alert", {}), "mini_visible": True})
        elif visible:
            side = int(geo["raster_px"])
            save_tile(sdir, valid, LAYERS[0], transparent_png(side))
            record.update({"file": f"{_stamp(valid)}_{LAYERS[0]}.{TILE_EXT}", "svg": None,
                           "alert": {"rain": False}, "mini_visible": True})
        else:
            record.update({"file": None, "svg": None, "alert": {"rain": False},
                           "mini_visible": False})
        if raining:
            track_raw = track_raw_geometry(sdir)
            record["track_raw"] = track_raw
            record["track_rain"] = build_track_rain(wc.dbz_from_red(red), geo, track_raw)
        append_snapshot_record(sdir, record)
        if not emit:
            return
        ready = await wait_for_start_time(sdir, READY_WAIT_TIMEOUT_S, READY_POLL_INTERVAL_S)
        if not ready:
            logger.warning("Session DB not ready; radar rows not emitted for %s", sdir)
            return
        self._maybe_emit_extent(first_fetch)
        _emit_radar_updated(sdir, first_fetch)
        _emit_weather_alert(sdir, first_fetch, record["alert"])
        records = read_snapshot_records(sdir)
        idx = max(i for i, r in enumerate(records) if r.get("snapshot") == sid)
        msg = tile_message(records, idx, sdir)
        _emit_weather_tile(sdir, first_fetch, msg.get("file"), msg.get("alert", {}), payload=msg)
        logger.debug("Radar frame %s handled (clear=%s)", sid, not raining)

    async def _loop(self) -> None:
        try:
            last_seen = last_recorded_snapshot(self._session_dir)
            attempts: dict[int, int] = {}
            immediate = True
            while True:
                if self._stop_due():
                    logger.info("Radar capture reached scheduled stop")
                    break
                sid = None
                if immediate:
                    immediate = False
                    polled = await poll_snapshot(self._session_dir)
                    if polled is not None and polled != last_seen:
                        sid = polled
                        await self._backfill(sid, last_seen)
                if sid is None:
                    sid = await self._await_new_snapshot(last_seen)
                    if sid is None:
                        logger.info("Radar capture reached scheduled stop")
                        break
                first_fetch = _now()
                self._maybe_emit_extent(first_fetch)
                result = await fetch_composite(self._session_dir, snapshot=sid)
                if result:
                    red, geo = result
                    await self._handle_snapshot(sid, first_fetch, red, geo)
                else:
                    attempts[sid] = attempts.get(sid, 0) + 1
                    if attempts[sid] < MAX_FETCH_ATTEMPTS:
                        await asyncio.sleep(FETCH_RETRY_S)
                        continue
                    logger.warning("Giving up on Rainviewer frame %s after %d attempts",
                                   sid, attempts[sid])
                last_seen = sid
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Weather radar capture loop crashed")
        finally:
            if self._task is asyncio.current_task():
                self._reset_state()


radar_capture = WeatherRadarCapture()
