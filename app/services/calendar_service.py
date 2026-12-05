"""Calendar service."""

import logging
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import icalendar
import pandas as pd

from app import settings
from app.config import CACHE_DIR

logger = logging.getLogger(__name__)

_SCHEDULE_TTL_S = 3600
_SCHEDULE_FETCH_RETRIES = 3
_SCHEDULE_RETRY_BACKOFF_S = 1.0
_STORE_FILE = "schedule.json"

_year_locks: dict[int, threading.Lock] = {}
_year_locks_guard = threading.Lock()

_schedule_cache: dict[tuple[int, bool], tuple[pd.DataFrame, float]] = {}

LOCATION_TO_COUNTRY = {
    "Austin": "United States",
    "Baku": "Azerbaijan",
    "Barcelona": "Spain",
    "Budapest": "Hungary",
    "Doha": "Qatar",
    "Las Vegas": "United States",
    "Madrid": "Spain",
    "Melbourne": "Australia",
    "Mexico City": "Mexico",
    "Miami": "United States",
    "Monte Carlo": "Monaco",
    "Montreal": "Canada",
    "Monza": "Italy",
    "Sao Paulo": "Brazil",
    "Sepang": "Malaysia",
    "Shanghai": "China",
    "Silverstone": "United Kingdom",
    "Singapore": "Singapore",
    "Spa-Francorchamps": "Belgium",
    "Spielberg": "Austria",
    "Suzuka": "Japan",
    "Yas Marina": "United Arab Emirates",
    "Zandvoort": "Netherlands",
}


_change_listeners: list = []
_change_listeners_guard = threading.Lock()


def add_change_listener(callback) -> None:
    with _change_listeners_guard:
        if callback not in _change_listeners:
            _change_listeners.append(callback)


def remove_change_listener(callback) -> None:
    with _change_listeners_guard:
        if callback in _change_listeners:
            _change_listeners.remove(callback)


def _notify_changed() -> None:
    with _change_listeners_guard:
        listeners = list(_change_listeners)
    for callback in listeners:
        callback()


def store_has_events(year: int) -> bool:
    return bool(_load_store(year)["events"])


def _store_path(year: int) -> Path:
    from app.services import event_key_service
    return event_key_service.season_path(CACHE_DIR, year) / _STORE_FILE


def _lock_for_year(year: int) -> threading.Lock:
    with _year_locks_guard:
        return _year_locks.setdefault(year, threading.Lock())


def _fetch(url: str) -> str:
    result = subprocess.run(["curl", "-sS", "-L", "--fail", url],
                             capture_output=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError("curl failed (exit %d) fetching %s: %s"
                            % (result.returncode, url, result.stderr.decode(errors="replace")))
    return result.stdout.decode("utf-8-sig", errors="replace")


def _dt_to_iso(dt: datetime | None) -> str | None:
    """Dt to iso."""
    if dt is None:
        return None
    if dt.tzinfo is not None and dt.utcoffset() == timedelta(0):
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return dt.isoformat()


def _parse_ics(text: str) -> list[dict]:
    events = []
    calendar = icalendar.Calendar.from_ical(text.lstrip("\ufeff"))
    for component in calendar.walk("VEVENT"):
        summary = str(component.get("SUMMARY", "")).strip()
        first_paren = summary.find("(")
        if not summary.startswith("F1:") or first_paren == -1 or not summary.endswith(")"):
            continue
        session_type = summary[3:first_paren].strip()
        event_name = summary[first_paren + 1:-1].strip()
        if not session_type or not event_name:
            continue
        dtstart_prop = component.get("DTSTART")
        dtstart = _dt_to_iso(dtstart_prop.dt) if dtstart_prop else None
        if not dtstart:
            continue
        dtend_prop = component.get("DTEND")
        location_prop = component.get("LOCATION")
        events.append({
            "year": int(dtstart[:4]),
            "event_name": event_name,
            "session_type": session_type,
            "start_utc": dtstart,
            "end_utc": _dt_to_iso(dtend_prop.dt) if dtend_prop else None,
            "location": str(location_prop).strip() if location_prop else None,
        })
    return events


def _load_store(year: int) -> dict:
    import json
    path = _store_path(year)
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {"events": [], "last_updated_utc": None}


def location_for_event(year: int, event_name: str) -> str | None:
    wanted = (event_name or "").casefold()
    for event in _load_store(year).get("events", []):
        if (event.get("event_name") or "").casefold() != wanted:
            continue
        for session in event.get("sessions") or []:
            if session.get("location"):
                return session["location"]
    return None


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def event_window(year: int, event_name: str) -> dict | None:
    events = _load_store(year).get("events", [])
    spans = []
    target = None
    for event in events:
        starts = [_parse_utc(s["start_utc"]) for s in event.get("sessions") or []
                  if s.get("start_utc")]
        ends = [_parse_utc(s["end_utc"]) for s in event.get("sessions") or []
                if s.get("end_utc")]
        if not starts or not ends:
            continue
        spans.append((min(starts), max(ends)))
        if event.get("event_name") == event_name and target is None:
            target = min(starts)
    if target is None:
        return None
    earlier = [end for _, end in spans if end < target]
    return {"names": [e.get("event_name") for e in events if e.get("event_name")],
            "previous_end_utc": max(earlier) if earlier else None,
            "first_start_utc": target}


def _save_store(year: int, store: dict) -> None:
    import json
    path = _store_path(year)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(store, f, indent=2, sort_keys=True)


def _event_is_past(event: dict, now: datetime) -> bool:
    """Event is past."""
    sessions = event.get("sessions") or []
    end_times = [s.get("end_utc") for s in sessions if s.get("end_utc")]
    if not end_times:
        return False
    last_end = max(datetime.fromisoformat(e) for e in end_times)
    if last_end.tzinfo is None:
        last_end = last_end.replace(tzinfo=timezone.utc)
    return last_end < now


def _merge(store: dict, fresh_sessions: list[dict]) -> set[str]:
    grouped: dict[tuple, list] = {}
    for s in fresh_sessions:
        grouped.setdefault((s["year"], s["event_name"]), []).append(s)

    by_key = {(e["year"], e["event_name"]): e for e in store["events"]}
    now = datetime.now(timezone.utc).isoformat()

    now_dt = datetime.now(timezone.utc)

    changed_keys: set[str] = set()
    seen_keys = set()
    for key, sessions in grouped.items():
        seen_keys.add(key)
        sessions_sorted = sorted(sessions, key=lambda s: s["start_utc"])
        if key in by_key:
            e = by_key[key]
            if _event_is_past(e, now_dt):
                continue
            if e["sessions"] != sessions_sorted or e["status"] != "active":
                changed_keys.add(key[1])
            e["sessions"] = sessions_sorted
            e["status"] = "active"
            e["last_seen_utc"] = now
        else:
            year, name = key
            e = {
                "year": year, "event_name": name,
                "sessions": sessions_sorted, "status": "active",
                "first_seen_utc": now, "last_seen_utc": now,
                "removed_utc": None,
            }
            store["events"].append(e)
            by_key[key] = e
            changed_keys.add(name)

    for key, e in by_key.items():
        if key not in seen_keys and e["status"] != "removed":
            e["status"] = "removed"
            e["removed_utc"] = now

    store["last_updated_utc"] = now
    return changed_keys


def refresh_store(year: int) -> tuple[dict, set[str]]:
    """Refresh store."""
    url = settings.get("endpoints.f1CalendarIcsUrl")
    all_sessions = _parse_ics(_fetch(url))
    if not all_sessions:
        raise RuntimeError("no sessions parsed from ICS feed at %s" % url)
    year_sessions = [s for s in all_sessions if s["year"] == year]

    with _lock_for_year(year):
        store = _load_store(year)
        had_events = bool(store["events"])
        removed_before = sum(1 for e in store["events"] if e["status"] == "removed")
        changed_keys = _merge(store, year_sessions)
        _save_store(year, store)
        removed_after = sum(1 for e in store["events"] if e["status"] == "removed")

    if changed_keys or removed_after > removed_before or (not had_events and store["events"]):
        _notify_changed()

    return store, changed_keys


def get_available_years() -> list[int]:
    """Get available years."""
    years = []
    from app.services import event_key_service
    for year_dir in event_key_service.season_dirs(CACHE_DIR):
        if not year_dir.name.isdigit():
            continue
        year = int(year_dir.name)
        store = _load_store(year)
        if any(e["status"] == "active" for e in store["events"]):
            years.append(year)
    return sorted(years, reverse=True)


def _event_to_schedule_row(event: dict, round_number: int) -> dict:
    sessions = event["sessions"]
    is_sprint = any(s["session_type"].lower().startswith("sprint") for s in sessions)
    location = (sessions[0].get("location") or "") if sessions else ""
    row = {
        "RoundNumber": round_number,
        "EventName": event["event_name"],
        "Country": LOCATION_TO_COUNTRY.get(location, ""),
        "Location": location,
        "EventDate": sessions[0]["start_utc"] if sessions else "",
        "EventFormat": "sprint_qualifying" if is_sprint else "conventional",
    }
    for i in range(1, 6):
        if i <= len(sessions):
            s = sessions[i - 1]
            row[f"Session{i}"] = s["session_type"]
            row[f"Session{i}DateUtc"] = s["start_utc"]
            row[f"Session{i}Date"] = s["start_utc"]
        else:
            row[f"Session{i}"] = None
            row[f"Session{i}DateUtc"] = None
            row[f"Session{i}Date"] = None
    return row


def get_event_schedule(
    year: int, include_testing: bool = False, force: bool = False
) -> pd.DataFrame:
    """Get event schedule."""
    key = (year, include_testing)
    cached = _schedule_cache.get(key)
    if not force and cached is not None and (time.monotonic() - cached[1]) < _SCHEDULE_TTL_S:
        return cached[0]

    store = None
    last_error: Exception | None = None
    for attempt in range(1, _SCHEDULE_FETCH_RETRIES + 1):
        try:
            store, _ = refresh_store(year)
            break
        except Exception as e:
            last_error = e
            logger.warning(
                "Calendar refresh for %s failed on attempt %d/%d: %s",
                year, attempt, _SCHEDULE_FETCH_RETRIES, e,
            )
            if attempt < _SCHEDULE_FETCH_RETRIES:
                time.sleep(_SCHEDULE_RETRY_BACKOFF_S * attempt)

    if store is None:
        store = _load_store(year)
        if not store["events"]:
            if cached is not None:
                logger.warning(
                    "Calendar refresh for %s failed all %d attempts; serving stale copy.",
                    year, _SCHEDULE_FETCH_RETRIES,
                )
                return cached[0]
            raise last_error

    events = [e for e in store["events"] if e["year"] == year and e["status"] == "active"]
    events.sort(key=lambda e: e["sessions"][0]["start_utc"] if e["sessions"] else "")

    rows = [_event_to_schedule_row(e, i + 1) for i, e in enumerate(events)]
    schedule = pd.DataFrame(rows)
    _schedule_cache[key] = (schedule, time.monotonic())
    return schedule
