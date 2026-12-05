import json
import logging
import os
import stat
from datetime import datetime, timedelta, timezone

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from app import settings
from app.config import CACHE_DIR
from app.services.f1_service import get_event_schedule
from app.services.calendar_service import get_available_years, refresh_store
from app.services import event_key_service, session_poller
from app.services.live_capture import live_capture
from app.services.event_key_service import (
    event_path, resolve_round_keys, resolve_round_key_by_location,
)

logger = logging.getLogger(__name__)


def _started_grace() -> timedelta:
    """Started grace."""
    minutes = settings.get("races.startedGraceMinutes", 10)
    try:
        minutes = float(minutes) if minutes is not None else 10
    except (TypeError, ValueError):
        minutes = 10
    return timedelta(minutes=minutes)

router = APIRouter()


def _find_round_key_for_location(location: str) -> str:
    """Find round key for location."""
    try:
        current_year = datetime.now(timezone.utc).year
        return resolve_round_key_by_location(current_year, location) or ""
    except Exception as e:
        logger.warning(f"Failed to find round_key for location '{location}': {e}")
        return ""


def _event_key_for_location(location: str) -> str | None:
    try:
        current_year = datetime.now(timezone.utc).year
        resolved = event_key_service.ensure_live_event_folder(
            current_year, location, now=datetime.now(timezone.utc))
        if resolved:
            return resolved["cache_key"]
    except Exception as e:
        logger.warning(f"Failed to resolve event key for location '{location}': {e}")
    return None


def _parse_session_date(event, session_index: int) -> datetime | None:
    date_utc_key = f"Session{session_index}DateUtc"
    date_key = f"Session{session_index}Date"

    session_date = None
    if date_utc_key in event.keys() and pd.notna(event[date_utc_key]):
        session_date = pd.to_datetime(event[date_utc_key])
    elif date_key in event.keys() and pd.notna(event[date_key]):
        session_date = pd.to_datetime(event[date_key])

    if session_date is not None and session_date.tzinfo is not None:
        session_date = session_date.replace(tzinfo=None)

    return session_date


@router.get("/schedule/next-session")
def get_next_session():
    """Get next session."""
    try:
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        current_year = now.year

        schedule = get_event_schedule(current_year, include_testing=True)

        for _, event in schedule.iterrows():
            for i in range(1, 6):
                session_key = f"Session{i}"
                if session_key not in event.keys() or pd.isna(event[session_key]):
                    continue
                session_name = event[session_key]
                if str(session_name) == 'None':
                    continue
                session_date = _parse_session_date(event, i)
                if session_date is None:
                    continue

                if session_date <= now - _started_grace():
                    continue

                return {
                    "event_name": event["EventName"],
                    "session_name": session_name,
                    "session_type": session_name,
                    "session_date": session_date.isoformat() + "Z",
                    "started": session_date <= now,
                    "round": int(event["RoundNumber"]) if pd.notna(event.get("RoundNumber")) else 0,
                    "is_testing": False,
                    "country": event.get("Country", ""),
                    "location": event.get("Location", ""),
                }

        raise HTTPException(status_code=404, detail="No upcoming sessions found")

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/schedule/live-capture")
def get_live_capture():
    """Get live capture."""
    info = session_poller.active_capture.get("info")
    if (not info or not session_poller.active_capture.get("session_id")
            or not live_capture.is_signalr_connected()):
        return Response(status_code=204)
    session_type = live_capture.get_session_type(session_poller.active_capture["session_id"])
    return {
        **info,
        "session_type": session_type,
        "page": session_poller.page_for(session_type),
        "round": _find_round_key_for_location(info.get("location", "")),
    }


@router.get("/schedule/connection-status")
def get_connection_status():
    return {"status": session_poller.connection_status()}


@router.post("/schedule/check-now")
async def check_now():
    """Check now."""
    return await session_poller.check_now()


@router.get("/years")
def get_years():
    """Get years."""
    return {"years": get_available_years()}


_FLAGS_CACHE: dict = {}
_FLAGS_CACHE_MAX = 256


def _regular_stat(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st if stat.S_ISREG(st.st_mode) else None


def _read_calibrated(path) -> bool:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return False
        meta = json.loads(fh.read())
    return isinstance(meta, dict) and isinstance(meta.get("calibration"), dict)


def _track_flags(year: int, cache_key: str | None) -> dict:
    flags = {"track_map": False, "calibrated": False}
    if not cache_key:
        return flags
    try:
        folder = event_path(CACHE_DIR, year, cache_key)
        if _regular_stat(folder / "trackMap.svg") is None:
            return flags
        flags["track_map"] = True
        meta_path = folder / "trackMetadata.json"
        st = _regular_stat(meta_path)
        if st is None:
            return flags
        key = (str(meta_path), st.st_mtime_ns, st.st_size)
        if key in _FLAGS_CACHE:
            flags["calibrated"] = _FLAGS_CACHE[key]
            return flags
        flags["calibrated"] = _read_calibrated(meta_path)
        while len(_FLAGS_CACHE) >= _FLAGS_CACHE_MAX:
            _FLAGS_CACHE.pop(next(iter(_FLAGS_CACHE)))
        _FLAGS_CACHE[key] = flags["calibrated"]
    except (OSError, ValueError, RecursionError):
        pass
    return flags


@router.get("/schedule/{year}")
def get_schedule(year: int):
    """Get schedule."""
    try:
        schedule = get_event_schedule(year)
        round_keys = resolve_round_keys(year)
        events = []
        for _, event in schedule.iterrows():
            sessions = []
            for i in range(1, 6):
                name = event.get(f"Session{i}")
                if not name or (isinstance(name, float) and pd.isna(name)):
                    continue
                d = event.get(f"Session{i}DateUtc")
                sessions.append({
                    "index": i,
                    "name": str(name),
                    "date_utc": str(d) if d is not None and not pd.isna(d) else None,
                })
            key_info = round_keys.get(event["EventName"])
            events.append({
                "round": key_info["round_key"] if key_info else str(event["RoundNumber"]),
                "cache_key": key_info["cache_key"] if key_info else None,
                "name": event["EventName"],
                "country": event["Country"],
                "location": event["Location"],
                "date": str(event["EventDate"]),
                "format": str(event.get("EventFormat", "")),
                "sessions": sessions,
                **_track_flags(year, key_info["cache_key"] if key_info else None),
            })
        return {"year": year, "events": events}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/refresh/{year}")
def refresh_year(year: int):
    """Refresh year."""
    try:
        _, changed_keys = refresh_store(year)
        return {"year": year, "success": True, "changed": sorted(changed_keys)}
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))
