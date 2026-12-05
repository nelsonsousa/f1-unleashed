"""Weather forecast."""

import asyncio
import json
import logging
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import aiohttp

from app import settings
from app.services.weather_icons import condition_for
from app.services.weather_radar import (
    WINDOW_MS,
    track_coord,
    wait_for_start_time,
    weather_row_exists,
)

logger = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
REFRESH_INTERVAL_S = 600
READY_WAIT_TIMEOUT_S = 120.0
READY_POLL_INTERVAL_S = 1.0


def _forecast_url() -> str:
    val = settings.get("weather.forecastUrl", FORECAST_URL)
    if isinstance(val, str) and val.strip():
        return val.strip()
    return FORECAST_URL

FORECAST_FILE = "weather_forecast.jsonl"


async def fetch_forecast(session_dir) -> Optional[dict]:
    coord = track_coord(session_dir)
    if not coord:
        logger.warning("forecast: no circuit coords for %r", session_dir)
        return None
    lat, lng = coord
    params = {
        "latitude": lat, "longitude": lng,
        "minutely_15": "weather_code,precipitation_probability,is_day",
        "forecast_minutely_15": 8,
        "timezone": "UTC",
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
            async with s.get(_forecast_url(), params=params) as r:
                if r.status != 200:
                    logger.warning("forecast HTTP %s", r.status)
                    return None
                raw = await r.json()
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.warning("forecast fetch failed: %s", e)
        return None
    m = raw.get("minutely_15", {})
    if not m.get("time"):
        return None
    return {
        "time": m.get("time", []),
        "weather_code": m.get("weather_code", []),
        "precipitation_probability": m.get("precipitation_probability", []),
        "is_day": m.get("is_day", []),
    }


def append_snapshot(session_dir: Path, captured_utc: datetime, forecast: dict) -> None:
    rec = {"captured": captured_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), **forecast}
    try:
        with open(Path(session_dir) / FORECAST_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError as e:
        logger.error("forecast snapshot write failed: %s", e)


_SLOT_INDEXES = (("Now", 0), ("15'", 1), ("30'", 2), ("60'", 4))


def _resolve_slot(rec: dict, idx: int) -> Optional[dict]:
    codes = rec.get("weather_code") or []
    if idx < 0 or idx >= len(codes):
        return None
    is_day_arr = rec.get("is_day") or []
    is_day = is_day_arr[idx] if idx < len(is_day_arr) and is_day_arr[idx] is not None else 1
    key, label = condition_for(codes[idx], is_day)
    wet = key in ("rain", "thunder", "snow")
    probs = rec.get("precipitation_probability") or []
    prob = probs[idx] if wet and idx < len(probs) else None
    return {"key": key, "label": label, "wet": wet, "prob": prob}


def rain_expected_next_hour(rec: Optional[dict], now: datetime) -> bool:
    """Rain expected next hour."""
    if not rec:
        return False
    now_utc = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    low = now_utc - timedelta(minutes=15)
    high = now_utc + timedelta(minutes=60)
    for idx, raw in enumerate(rec.get("time") or []):
        try:
            start = datetime.fromisoformat(raw)
        except (TypeError, ValueError):
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        if low <= start <= high:
            slot = _resolve_slot(rec, idx)
            if slot and slot["wet"]:
                return True
    return False


def _slot_start(raw) -> Optional[datetime]:
    try:
        start = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None
    return start if start.tzinfo else start.replace(tzinfo=timezone.utc)


def _slots_between(rec: Optional[dict], low: datetime, high: datetime) -> list[int]:
    """Slots between."""
    if not rec:
        return []
    out = []
    for idx, raw in enumerate(rec.get("time") or []):
        start = _slot_start(raw)
        if start is not None and low < start <= high:
            out.append(idx)
    return out


def om_rain_now(rec: Optional[dict], now: datetime) -> bool:
    """Om rain now."""
    now_utc = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    for idx in _slots_between(rec, now_utc - timedelta(minutes=15), now_utc):
        slot = _resolve_slot(rec, idx)
        if slot and slot["wet"]:
            return True
    return False


def om_max_probability_next_hour(rec: Optional[dict], now: datetime) -> float:
    """Om max probability next hour."""
    now_utc = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    probs = (rec or {}).get("precipitation_probability") or []
    best = 0.0
    for idx in _slots_between(rec, now_utc - timedelta(minutes=15), now_utc + timedelta(minutes=60)):
        if idx < len(probs) and isinstance(probs[idx], (int, float)):
            best = max(best, float(probs[idx]))
    return best


def _build_slots(rec: dict) -> list[dict]:
    """Build slots."""
    slots: list[dict] = []
    now = _resolve_slot(rec, 0)
    if not now:
        return slots
    now["wet"] = False
    now["prob"] = None
    slots.append({"when": "Now", **now})
    for when, idx in _SLOT_INDEXES[1:]:
        s = _resolve_slot(rec, idx)
        if s:
            slots.append({"when": when, **s})
    return slots


def _emit_forecast_updated(session_dir: Path, fetched_at: datetime, rec: dict) -> None:
    """Emit forecast updated."""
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
        payload = {"captured": rec.get("captured"), "slots": _build_slots(rec)}
        if weather_row_exists(db, "weatherForecast", offset_ms - WINDOW_MS, offset_ms):
            return
        db.save_messages([
            (offset_ms, "weatherForecast", json.dumps(payload)),
        ])
    except sqlite3.Error:
        logger.warning("Failed to emit weatherForecast for %s", session_dir)
    finally:
        db.close()


class ForecastCapture:
    """Forecast capture."""

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._active_key: Optional[str] = None
        self._session_dir: Optional[Path] = None
        self._meeting_name: Optional[str] = None
        self._stop_at: Optional[datetime] = None
        self.latest: Optional[dict] = None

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
            self._cancel()
        self._active_key = key
        self._session_dir = Path(session_dir)
        self._meeting_name = meeting_name
        self._stop_at = stop_at
        self.latest = None
        self._task = asyncio.create_task(self._loop())
        logger.info("Forecast capture started for %s -> %s", meeting_name, key)

    def stop(self) -> None:
        self._cancel()
        self._active_key = None
        self._session_dir = None
        self._meeting_name = None
        self._stop_at = None
        self.latest = None

    def schedule_stop(self, when: datetime) -> None:
        if self.active:
            self._stop_at = when

    def _cancel(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    async def _loop(self) -> None:
        try:
            while True:
                if self._stop_at and datetime.now(timezone.utc) >= self._stop_at:
                    break
                fc = await fetch_forecast(self._session_dir)
                if fc:
                    now = datetime.now(timezone.utc)
                    append_snapshot(self._session_dir, now, fc)
                    rec = {"captured": now.strftime("%Y-%m-%dT%H:%M:%SZ"), **fc}
                    self.latest = rec
                    if await wait_for_start_time(self._session_dir, READY_WAIT_TIMEOUT_S,
                                                 READY_POLL_INTERVAL_S):
                        _emit_forecast_updated(self._session_dir, now, rec)
                    else:
                        logger.warning("Session DB not ready; forecast row not emitted for %s",
                                       self._session_dir)
                await asyncio.sleep(REFRESH_INTERVAL_S)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("forecast capture loop failed")


forecast_capture = ForecastCapture()
