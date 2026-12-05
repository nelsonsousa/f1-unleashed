"""Weather ingest."""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from app.services.weather_contours import compass16
from app.services.weather_forecast import FORECAST_FILE, _build_slots
from app.services.weather_radar import (
    ISO_FORMAT,
    LAYERS,
    WINDOW_MS,
    read_snapshot_records,
    tile_message,
    track_coord,
    weather_row_exists,
)

logger = logging.getLogger(__name__)

STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
CAPTURED_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
WEATHER_TOPICS = ("weatherForecast", "weatherTiles", "weatherAlert",
                  "weatherRadarUpdated", "weatherRadarExtent")


def _offset_ms(ts: datetime, start_time: datetime) -> int:
    return int((ts - start_time).total_seconds() * 1000)


def _forecast_rows(session_dir: Path, start_time: datetime) -> list:
    path = session_dir / FORECAST_FILE
    if not path.is_file():
        return []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        logger.warning("weather ingest: cannot read %s: %s", path, e)
        return []
    out = []
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            captured = rec["captured"]
            ts = datetime.strptime(captured, CAPTURED_FORMAT).replace(tzinfo=timezone.utc)
            payload = {"captured": captured, "slots": _build_slots(rec)}
        except (ValueError, KeyError, TypeError, AttributeError):
            logger.warning("weather ingest: skipping bad forecast line %d in %s", n, path)
            continue
        out.append((_offset_ms(ts, start_time), "weatherForecast", json.dumps(payload)))
    return out


def _alert_message(alert: dict) -> str:
    from app.services.weather_contours import alert_message
    return alert_message(alert)


def _extent_row(session_dir: Path, start_time: datetime, first_ts: datetime, geo: dict):
    coord = track_coord(session_dir)
    if not coord or not geo:
        return None
    lat, lng = coord
    try:
        extent = {
            "lat": lat,
            "lng": lng,
            "tile_zoom": geo["zoom"],
            "composite_tiles": geo["tiles"],
            "tile_width_m": geo["width_m"],
            "tile_height_m": geo.get("height_m", geo["width_m"]),
            "circuit_frac_x": geo["circuit_frac_x"],
            "circuit_frac_y": geo["circuit_frac_y"],
        }
    except KeyError:
        return None
    return (_offset_ms(first_ts, start_time), "weatherRadarExtent", json.dumps(extent))


def _record_rows(session_dir: Path, start_time: datetime, records: list) -> list:
    out = []
    stamps = []
    geo = None
    for idx, rec in enumerate(records):
        if rec.get("backfill"):
            continue
        try:
            ts = datetime.strptime(rec["fetched_at"], ISO_FORMAT).replace(tzinfo=timezone.utc)
            alert = rec.get("alert") or {"rain": False}
            message = _alert_message(alert)
            msg = tile_message(records, idx, session_dir)
        except (ValueError, KeyError, TypeError, AttributeError):
            logger.warning("weather ingest: skipping bad snapshot record %d", idx)
            continue
        offset = _offset_ms(ts, start_time)
        stamps.append(ts)
        geo = geo or rec.get("geometry")
        out.append((offset, "weatherRadarUpdated", json.dumps({"layer": LAYERS[0]})))
        out.append((offset, "weatherAlert",
                    json.dumps({"type": "rain", "message": message})))
        if rec.get("clear") or rec.get("svg") or "track_rain" in rec:
            out.append((offset, "weatherTiles", json.dumps(msg)))
    if stamps:
        row = _extent_row(session_dir, start_time, min(stamps), geo)
        if row:
            out.append(row)
    return out


def _legacy_records(folder: Path) -> list:
    import numpy as np
    from PIL import Image
    from app.services.weather_radar import mini_radar_visible, rain_mask
    out = []
    for jp in sorted(folder.glob("*.json")):
        stamp, _, layer = jp.stem.partition("_")
        try:
            ts = datetime.strptime(stamp, STAMP_FORMAT).replace(tzinfo=timezone.utc)
            data = json.loads(jp.read_bytes().decode("utf-8"))
            alert = data.get("alert", {})
            _alert_message(alert)
            geo = data.get("geometry") if isinstance(data.get("geometry"), dict) else None
        except (ValueError, OSError, AttributeError, TypeError):
            logger.warning("weather ingest: skipping bad tile file %s", jp)
            continue
        png = jp.with_suffix(".png")
        raining, visible = True, False
        if png.is_file() and geo:
            try:
                red = np.asarray(Image.open(png).convert("L"))
                raining = bool(rain_mask(red).any())
                visible = raining and mini_radar_visible(red, geo)
            except (OSError, ValueError, KeyError, TypeError):
                logger.warning("weather ingest: cannot read tile %s", png)
        svg = jp.with_suffix(".svg")
        iso = ts.strftime(ISO_FORMAT)
        out.append({
            "snapshot": None, "valid_time": iso, "offset_s": 0, "fetched_at": iso,
            "clear": not raining, "file": png.name if png.is_file() else None,
            "svg": svg.name if svg.is_file() else None, "alert": alert,
            "mini_visible": visible, "geometry": geo,
        })
    return out


def _tile_rows(session_dir: Path, start_time: datetime) -> list:
    records = read_snapshot_records(session_dir)
    if not records:
        folder = session_dir / "weather"
        if not folder.is_dir():
            return []
        records = _legacy_records(folder)
    return _record_rows(session_dir, start_time, records)


def build_weather_rows(session_dir, start_time: datetime) -> list:
    session_dir = Path(session_dir)
    rows = _forecast_rows(session_dir, start_time) + _tile_rows(session_dir, start_time)
    rows.sort()
    return rows


def _start_time_of(db):
    start_raw = db.get_meta("start_time")
    if not start_raw:
        return None
    start_time = datetime.fromisoformat(start_raw)
    if start_time.tzinfo is None:
        start_time = start_time.replace(tzinfo=timezone.utc)
    return start_time


def _unwritten(rows: list, db) -> list:
    new = []
    taken = set()
    for offset, topic, data in rows:
        if (topic, offset) in taken:
            continue
        if weather_row_exists(db, topic, offset, offset + WINDOW_MS):
            continue
        taken.add((topic, offset))
        new.append((offset, topic, data))
    return new


def ingest_weather(session_dir, db) -> int:
    start_time = _start_time_of(db)
    if start_time is None:
        return 0
    new = _unwritten(build_weather_rows(session_dir, start_time), db)
    if new:
        db.save_messages(new)
    return len(new)


class WeatherFeed:
    def __init__(self, session_dir) -> None:
        self._session_dir = Path(session_dir)
        self._pending = None
        self._failed = False

    def release(self, db, edge_ms: int) -> int:
        if self._failed:
            return 0
        try:
            if self._pending is None:
                start_time = _start_time_of(db)
                if start_time is None:
                    return 0
                self._pending = build_weather_rows(self._session_dir, start_time)
            ready = 0
            while ready < len(self._pending) and self._pending[ready][0] <= edge_ms:
                ready += 1
            batch, self._pending = self._pending[:ready], self._pending[ready:]
            new = _unwritten(batch, db)
            if new:
                db.save_messages(new)
            return len(new)
        except Exception:
            self._failed = True
            self._pending = []
            logger.exception("Weather ingest failed for %s", self._session_dir)
            return 0

    def final_read(self, db) -> int:
        self._pending = None
        self._failed = False
        return self.release(db, 1 << 62)

    def trim_past_edge(self, db) -> int:
        marks = ",".join("?" * len(WEATHER_TOPICS))
        row = db._conn.execute(
            "SELECT MAX(offset_ms) FROM messages WHERE topic NOT IN (" + marks + ")",
            WEATHER_TOPICS,
        ).fetchone()
        if not row or row[0] is None:
            return 0
        cur = db._conn.execute(
            "DELETE FROM messages WHERE topic IN (" + marks + ") AND offset_ms > ?",
            WEATHER_TOPICS + (row[0],),
        )
        db._conn.commit()
        return cur.rowcount

    def drop_remaining(self) -> int:
        dropped = len(self._pending or ())
        self._pending = []
        if dropped:
            logger.info("Weather ingest dropped %d rows past the last data message for %s",
                        dropped, self._session_dir)
        return dropped
