"""Event key service."""

import json
import logging
import os
import re
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from app import settings
from app.services.calendar_service import _load_store as _load_calendar_store
from app.services import circuit_geo
from app.services.track_map_validator import truncate_to_grand_prix

logger = logging.getLogger(__name__)


def sanitize_location(location: str) -> str:
    folded = unicodedata.normalize("NFKD", location or "")
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    folded = re.sub(r"[^A-Za-z0-9]+", "-", folded).strip("-")
    return folded


def sanitize_session_name(name: str) -> str:
    return re.sub(r"\s+", "", name or "")


def build_cache_key(location: str, date: str) -> str:
    return f"{sanitize_location(location)}_{date}"


_NEW_KEY_RE = re.compile(r"^(?P<location>.+)_(?P<date>\d{4}-\d{2}-\d{2})$")
_LEGACY_KEY_RE = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})_(?P<location>.+)$")


def _valid_date(text: str) -> bool:
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return False
    return True


def parse_cache_key(key) -> dict | None:
    if not isinstance(key, str):
        return None
    for pattern, legacy in ((_NEW_KEY_RE, False), (_LEGACY_KEY_RE, True)):
        match = pattern.match(key)
        if match and _valid_date(match.group("date")):
            return {"location": match.group("location"), "date": match.group("date"), "legacy": legacy}
    return None


def cache_key_sort_key(key) -> tuple:
    parsed = parse_cache_key(key)
    if parsed is None:
        return (1, "", str(key or ""))
    return (0, parsed["date"], parsed["location"])


def season_path(cache_root, year) -> Path:
    return Path(cache_root) / str(year)


def event_path(cache_root, year, cache_key: str) -> Path:
    return season_path(cache_root, year) / cache_key


def session_path(cache_root, year, cache_key: str, session_name: str) -> Path:
    return event_path(cache_root, year, cache_key) / sanitize_session_name(session_name)


def _has_unsafe_chars(text: str) -> bool:
    return any(c in "/\\" or c.isspace() or unicodedata.category(c).startswith("C") for c in text)


MAX_COMPONENT_BYTES = 255
MAX_LEGACY_ID_BYTES = 1024


def _safe_component(value) -> bool:
    text = str(value)
    return (bool(text) and text not in (".", "..") and not _has_unsafe_chars(text)
            and len(text.encode("utf-8")) <= MAX_COMPONENT_BYTES)


def _valid_year(year) -> bool:
    text = str(year)
    return text.isascii() and text.isdigit()


def session_id_prefix(year, cache_key: str) -> str:
    return f"{year}_{cache_key}_"


def session_id(year, cache_key: str, session_name: str) -> str | None:
    session = sanitize_session_name(session_name)
    if not _valid_year(year) or not _safe_component(cache_key) or not _safe_component(session):
        return None
    return session_id_prefix(year, cache_key) + session


def parse_session_id(value: str) -> tuple[int, str, str] | None:
    year, sep, rest = (value or "").partition("_")
    cache_key, sep2, session = rest.rpartition("_")
    if not (sep and sep2 and _valid_year(year)):
        return None
    session = sanitize_session_name(session)
    if not _safe_component(cache_key) or not _safe_component(session):
        return None
    return int(year), cache_key, session


def season_dirs(cache_root) -> list[Path]:
    root = Path(cache_root)
    if not root.is_dir():
        return []
    return [p for p in root.iterdir() if p.is_dir()]


def legacy_session_path(cache_root, session_id: str) -> Path | None:
    if not session_id or "\\" in session_id or _has_unsafe_chars(session_id.replace("/", "")):
        return None
    if (len(session_id.encode("utf-8")) > MAX_LEGACY_ID_BYTES
            or any(len(part.encode("utf-8")) > MAX_COMPONENT_BYTES for part in session_id.split("/"))):
        return None
    base = Path(cache_root).resolve()
    candidate = (Path(cache_root) / session_id).resolve()
    if candidate != base and candidate.is_relative_to(base):
        return candidate
    return None


def holds_capture(path: Path) -> bool:
    return path.is_dir() and (path / "live.jsonl").exists()


def _parse_iso(s: str) -> datetime:
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _first_session_start(event: dict) -> datetime:
    return min(_parse_iso(s["start_utc"]) for s in event["sessions"])


def _active_events(year: int) -> list[dict]:
    store = _load_calendar_store(year)
    return [e for e in store["events"] if e["year"] == year and e["status"] == "active"]


def _grand_prix_session(event: dict) -> dict | None:
    """Grand prix session."""
    for session in event.get("sessions") or []:
        if session.get("session_type") == "Grand Prix":
            return session
    return None


def _match_event_by_name(year: int, event_name: str) -> dict | None:
    """Match event by name."""
    target = truncate_to_grand_prix(event_name).casefold()
    for event in _active_events(year):
        if truncate_to_grand_prix(event["event_name"]).casefold() == target:
            return event
    return None


def _match_event_by_location(year: int, location: str) -> dict | None:
    """Match event by location."""
    if not location:
        return None
    for event in _active_events(year):
        sessions = event.get("sessions") or []
        event_location = (sessions[0].get("location") if sessions else "") or ""
        if circuit_geo.locations_match(location, event_location):
            return event
    return None


NAME_MATCH_DAYS = 4


def _match_event_by_name_and_date(year: int, event_name: str, date: str | None) -> dict | None:
    if not event_name or not date or not _valid_date(date):
        return None
    target = truncate_to_grand_prix(event_name).casefold()
    wanted = datetime.fromisoformat(date).date()
    best = None
    for event in _active_events(year):
        if truncate_to_grand_prix(event["event_name"]).casefold() != target:
            continue
        gaps = [abs((_parse_iso(s["start_utc"]).astimezone(timezone.utc).date() - wanted).days)
                for s in event.get("sessions") or [] if s.get("start_utc")]
        if gaps and min(gaps) <= NAME_MATCH_DAYS and (best is None or min(gaps) < best[0]):
            best = (min(gaps), event)
    return best[1] if best else None


def _key_date_session(event: dict) -> dict | None:
    sessions = [s for s in event.get("sessions") or [] if s.get("start_utc")]
    if not sessions:
        return None
    race = _grand_prix_session(event)
    if race is not None and race.get("start_utc"):
        return race
    return max(sessions, key=lambda s: _parse_iso(s["start_utc"]))


def compute_cache_key_for_event(event: dict) -> str | None:
    """Compute cache key for event."""
    keyed = _key_date_session(event)
    if keyed is None:
        return None
    date = _parse_iso(keyed["start_utc"]).astimezone(timezone.utc).date().isoformat()
    sessions = event.get("sessions") or []
    location = (sessions[0].get("location") if sessions else "") or ""
    return build_cache_key(location, date)


def resolve_cache_key_for_event(year: int, event_name: str) -> dict | None:
    """Resolve cache key for event."""
    found = locate(year, name=event_name)
    if found is None or found["event"] is None:
        return None
    return {"event_name": found["event_name"], "location": found["location"], "cache_key": found["cache_key"]}


def resolve_cache_key_for_location(year: int, location: str) -> dict | None:
    """Resolve cache key for location."""
    found = locate(year, location=location)
    if found is None or found["event"] is None:
        return None
    return {"event_name": found["event_name"], "location": found["location"], "cache_key": found["cache_key"]}


def _resolved_key(year: int, event: dict, candidates: list | None = None) -> str | None:
    computed = compute_cache_key_for_event(event)
    if computed is None:
        return None
    if candidates is None:
        root = _default_cache_root()
        candidates = _candidates(root, year, load_register(root, year))
    hit = _pick_candidate(candidates, _event_location(event),
                          parse_cache_key(computed)["date"], preferred=computed)
    return hit[0] if hit is not None else computed


def resolve_round_keys(year: int, now: datetime | None = None) -> dict:
    """Resolve round keys."""
    events = sorted(_active_events(year), key=_first_session_start)
    root = _default_cache_root()
    candidates = _candidates(root, year, load_register(root, year))

    result = {}
    for i, event in enumerate(events):
        sessions = event.get("sessions") or []
        location = (sessions[0].get("location") if sessions else "") or ""
        round_key = str(i + 1)
        result[event["event_name"]] = {
            "round_key": round_key,
            "location": location,
            "cache_key": _resolved_key(year, event, candidates),
        }
    return result


def resolve_event(year: int, event_name: str, now: datetime | None = None) -> dict | None:
    round_keys = resolve_round_keys(year, now)
    if event_name in round_keys:
        return round_keys[event_name]
    target = truncate_to_grand_prix(event_name).casefold()
    for name, info in round_keys.items():
        if truncate_to_grand_prix(name).casefold() == target:
            return info
    return None


def resolve_event_name_for_cache_key(year: int, cache_key: str, now: datetime | None = None) -> str | None:
    """Resolve event name for cache key."""
    found = event_for_cache_key(year, cache_key)
    return found["event_name"] if found else None


def resolve_round_key_by_location(year: int, location: str, now: datetime | None = None) -> str | None:
    """Resolve round key by location."""
    if not location:
        return None
    for event_name, info in resolve_round_keys(year, now).items():
        if circuit_geo.locations_match(location, info["location"] or ""):
            return info["round_key"]
    return None


def event_coordinates(event_dir: Path) -> tuple[float, float] | None:
    """Event coordinates."""
    event_dir = Path(event_dir)
    if settings.fed_by_ds():
        try:
            meta = json.loads((event_dir / "trackMetadata.json").read_text())
        except (OSError, ValueError):
            return None
        geo = circuit_geo.valid_sf_geo(meta.get("sf_geo")) if isinstance(meta, dict) else None
        return (float(geo["lat"]), float(geo["lon"])) if geo else None
    parsed = parse_cache_key(event_dir.name)
    year = event_dir.parent.name
    known = (event_for_cache_key(int(year), event_dir.name, event_dir.parent.parent)
             if parsed and _valid_year(year) else None)
    location = (known or {}).get("location") or (parsed["location"] if parsed else event_dir.name)
    anchor = circuit_geo.resolve_sf_anchor(location)
    return (float(anchor["lat"]), float(anchor["lon"])) if anchor else None


REGISTER_FILE = "cache_register.json"
REGISTER_SCHEMA = 1
NAME_KINDS = ("event", "location", "official", "circuit")

_SESSION_NAMES = {
    "Practice1": ("Practice 1", "FP1"),
    "Practice2": ("Practice 2", "FP2"),
    "Practice3": ("Practice 3", "FP3"),
    "SprintQualifying": ("Sprint Qualifying", "SQ"),
    "Sprint": ("S",),
    "Qualifying": ("Q",),
    "Race": ("Grand Prix", "GrandPrix", "R"),
}


def canonical_session_name(session_type: str) -> str:
    compact = sanitize_session_name(session_type)
    for canonical, aliases in _SESSION_NAMES.items():
        if compact == canonical or session_type in aliases or compact in (sanitize_session_name(a) for a in aliases):
            return canonical
    return compact


def _session_names(canonical: str, session_type: str | None = None) -> list[str]:
    names = [canonical, *_SESSION_NAMES.get(canonical, ())]
    if session_type:
        names.append(session_type)
    return _dedupe(names)


def _dedupe(values) -> list[str]:
    seen = []
    for value in values:
        if isinstance(value, str) and value.strip() and value not in seen:
            seen.append(value)
    return seen


def _event_location(event: dict | None) -> str:
    sessions = (event or {}).get("sessions") or []
    return (sessions[0].get("location") if sessions else "") or ""


def collect_query_names(event: dict | None = None, location: str | None = None,
                        official_names=(), circuit_names=()) -> dict:
    location = location or _event_location(event)
    locations = [location] if location else []
    locations.extend(circuit_geo.location_aliases(location))
    sessions = []
    for session in (event or {}).get("sessions") or []:
        sessions.extend(_session_names(canonical_session_name(session.get("session_type") or ""),
                                       session.get("session_type")))
    return {
        "event": _dedupe([(event or {}).get("event_name")]),
        "location": _dedupe(locations),
        "official": _dedupe(official_names or ()),
        "circuit": _dedupe(circuit_names or ()),
        "session": _dedupe(sessions),
    }


def register_path(cache_root, year) -> Path:
    return season_path(cache_root, year) / REGISTER_FILE


def _empty_register(year) -> dict:
    return {"schema": REGISTER_SCHEMA, "year": int(year), "events": {}}


def load_register(cache_root, year) -> dict:
    try:
        with open(register_path(cache_root, year)) as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return _empty_register(year)
    if not isinstance(data, dict) or not isinstance(data.get("events"), dict):
        return _empty_register(year)
    data.setdefault("schema", REGISTER_SCHEMA)
    data["year"] = int(year)
    return data


def save_register(cache_root, year, register: dict) -> Path:
    path = register_path(cache_root, year)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=REGISTER_FILE + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(register, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def _merge_names(entry: dict, names: dict) -> None:
    held = entry.setdefault("names", {})
    for kind in NAME_KINDS:
        held[kind] = _dedupe([*(held.get(kind) or []), *names.get(kind, [])])


def _is_session_folder_name(name: str) -> bool:
    return not name.startswith(".") and name in _SESSION_NAMES


def _merge_sessions(entry: dict, event: dict | None, present: set) -> None:
    sessions = entry.setdefault("sessions", {})
    for name in [n for n, held in sessions.items()
                 if not _is_session_folder_name(n) and not held.get("start_utc")]:
        del sessions[name]
    for session in (event or {}).get("sessions") or []:
        canonical = canonical_session_name(session.get("session_type") or "")
        held = sessions.setdefault(canonical, {})
        held["names"] = _dedupe([*(held.get("names") or []),
                                 *_session_names(canonical, session.get("session_type"))])
        held["start_utc"] = session.get("start_utc")
        held["end_utc"] = session.get("end_utc")
    for canonical in present:
        held = sessions.setdefault(canonical, {})
        held["names"] = _dedupe([*(held.get("names") or []), *_session_names(canonical)])
    for canonical, held in sessions.items():
        held["folder_present"] = canonical in present


def _present_sessions(cache_root, year, cache_key: str) -> set:
    folder = event_path(cache_root, year, cache_key)
    if not folder.is_dir():
        return set()
    return {p.name for p in folder.iterdir() if p.is_dir() and _is_session_folder_name(p.name)}


def record_event(register: dict, cache_key: str, event: dict | None = None,
                 official_names=(), circuit_names=(), cache_root=None) -> dict:
    parsed = parse_cache_key(cache_key)
    if parsed is None:
        raise ValueError(f"not a dated cache key: {cache_key!r}")
    entry = register["events"].setdefault(cache_key, {
        "folder": cache_key,
        "location": parsed["location"],
        "date": parsed["date"],
        "date_source": "folder",
        "legacy_shape": parsed["legacy"],
        "names": {},
        "sessions": {},
    })
    if event is not None:
        keyed = compute_cache_key_for_event(event)
        event_date = parse_cache_key(keyed)["date"] if keyed else None
        if event_date and event_date != entry["date"]:
            entry["calendar_date"] = event_date
        elif event_date:
            entry["date_source"] = "calendar"
            entry.pop("calendar_date", None)
    present = (_present_sessions(cache_root, register["year"], cache_key)
               if cache_root is not None else {k for k, v in entry["sessions"].items() if v.get("folder_present")})
    names = collect_query_names(event=event, location=entry["location"],
                                official_names=official_names, circuit_names=circuit_names)
    session_names = names.pop("session")
    _merge_names(entry, names)
    entry["names"]["session"] = _dedupe([*(entry["names"].get("session") or []), *session_names])
    _merge_sessions(entry, event, present)
    return entry


def _same_place(folder_location: str, event_location: str) -> bool:
    if sanitize_location(folder_location).casefold() == sanitize_location(event_location).casefold():
        return True
    return circuit_geo.locations_match(folder_location, event_location)


def _match_events_to_folders(parsed_folders: dict, events: list[dict]) -> dict:
    keyed = []
    for event in events:
        key = compute_cache_key_for_event(event)
        if key:
            keyed.append((event, parse_cache_key(key)))
    matches, claimed = {}, set()
    for folder, parsed in parsed_folders.items():
        for index, (event, event_parsed) in enumerate(keyed):
            if index in claimed:
                continue
            if parsed["date"] == event_parsed["date"] and _same_place(parsed["location"], event_parsed["location"]):
                matches[folder] = event
                claimed.add(index)
                break
    for folder, parsed in parsed_folders.items():
        if folder in matches:
            continue
        candidates = [i for i, (_, ep) in enumerate(keyed)
                      if i not in claimed and _same_place(parsed["location"], ep["location"])]
        if len(candidates) == 1:
            matches[folder] = keyed[candidates[0]][0]
            claimed.add(candidates[0])
    return matches


def backfill_register(cache_root, year, register: dict | None = None, events: list[dict] | None = None) -> dict:
    register = register if register is not None else load_register(cache_root, year)
    if events is None:
        events = _active_events(year)
    season = season_path(cache_root, year)
    parsed_folders = {}
    if season.is_dir():
        for child in sorted(season.iterdir()):
            parsed = parse_cache_key(child.name) if child.is_dir() else None
            if parsed is not None:
                parsed_folders[child.name] = parsed
    matches = _match_events_to_folders(parsed_folders, events)
    for folder in parsed_folders:
        record_event(register, folder, event=matches.get(folder), cache_root=cache_root)
        register["events"][folder].pop("folder_present", None)
    for folder, entry in register["events"].items():
        if folder not in parsed_folders:
            entry["folder_present"] = False
            for held in (entry.get("sessions") or {}).values():
                held["folder_present"] = False
    return register


def refresh_register(cache_root, year, events: list[dict] | None = None) -> dict:
    before = load_register(cache_root, year)
    after = backfill_register(cache_root, year, register=json.loads(json.dumps(before)), events=events)
    if after != before or (not register_path(cache_root, year).exists() and after["events"]):
        save_register(cache_root, year, after)
    return after


def _year_dirs(cache_root) -> list[Path]:
    return sorted(p for p in season_dirs(cache_root) if len(p.name) == 4 and _valid_year(p.name))


def _has_dated_folder(season: Path) -> bool:
    try:
        return any(child.is_dir() and parse_cache_key(child.name) is not None for child in season.iterdir())
    except OSError:
        return False


def sync_registers_at_startup(cache_root=None) -> dict:
    results = {}
    try:
        root = cache_root if cache_root is not None else _default_cache_root()
        seasons = _year_dirs(root)
    except Exception:
        logger.exception("Register sync: cannot list the cache root")
        return results
    for season in seasons:
        year = int(season.name)
        try:
            if not register_path(root, year).exists() and not _has_dated_folder(season):
                continue
            before = register_path(root, year).read_bytes() if register_path(root, year).exists() else None
            refresh_register(root, year)
            after = register_path(root, year).read_bytes() if register_path(root, year).exists() else None
            results[year] = "unchanged" if before == after else ("built" if before is None else "updated")
            if before != after:
                logger.info("Register sync: %s register for %s", results[year], year)
        except Exception:
            results[year] = "failed"
            logger.exception("Register sync failed for season %s", year)
    return results


def _default_cache_root():
    from app import config
    return config.CACHE_DIR


def _event_end(session: dict) -> datetime | None:
    end = session.get("end_utc")
    return _parse_iso(end) if end else None


def _match_event_by_instant(year: int, instant: datetime) -> dict | None:
    instant = instant if instant.tzinfo else instant.replace(tzinfo=timezone.utc)
    instant = instant.astimezone(timezone.utc)
    for event in _active_events(year):
        for session in event.get("sessions") or []:
            if not session.get("start_utc"):
                continue
            start, end = _parse_iso(session["start_utc"]), _event_end(session)
            if end is not None and start <= instant <= end:
                return event
    return _match_event_by_date(year, instant.date().isoformat())


def _match_event_by_date(year: int, date: str) -> dict | None:
    for event in _active_events(year):
        for session in event.get("sessions") or []:
            if session.get("start_utc") and _parse_iso(session["start_utc"]).astimezone(
                    timezone.utc).date().isoformat() == date:
                return event
    return None


def _candidates(cache_root, year, register: dict) -> list[tuple[str, dict, str]]:
    found, seen = [], set()
    for folder in register.get("events", {}):
        parsed = parse_cache_key(folder)
        if parsed is not None and folder not in seen:
            seen.add(folder)
            found.append((folder, parsed, "register"))
    season = season_path(cache_root, year)
    if season.is_dir():
        for child in sorted(season.iterdir()):
            parsed = parse_cache_key(child.name) if child.is_dir() else None
            if parsed is not None and child.name not in seen:
                seen.add(child.name)
                found.append((child.name, parsed, "folder"))
    return found


def _pick_candidate(candidates, location: str, date: str | None, preferred: str | None = None):
    same_place = [c for c in candidates if _same_place(c[1]["location"], location)]
    if date is not None:
        exact = [c for c in same_place if c[1]["date"] == date]
        if exact:
            registered = [c for c in exact if c[2] == "register"]
            for c in registered or exact:
                if c[0] == preferred:
                    return c
            return (registered or exact)[0]
    return same_place[0] if len(same_place) == 1 else None


def _pick_by_register_name(register: dict, name: str):
    target = truncate_to_grand_prix(name).casefold()
    for folder, entry in register.get("events", {}).items():
        for known in (entry.get("names") or {}).get("event") or []:
            if truncate_to_grand_prix(known).casefold() == target:
                return folder
    return None


def _session_canonical(session) -> str | None:
    return canonical_session_name(session) if session else None


def _result(year, cache_root, cache_key, source, event, location, date, session) -> dict:
    parsed = parse_cache_key(cache_key)
    return {
        "year": int(year),
        "cache_key": cache_key,
        "folder": event_path(cache_root, year, cache_key),
        "exists": event_path(cache_root, year, cache_key).is_dir(),
        "source": source,
        "legacy": bool(parsed and parsed["legacy"]),
        "event_name": (event or {}).get("event_name"),
        "location": location or (parsed["location"] if parsed else ""),
        "date": date or (parsed["date"] if parsed else None),
        "session": _session_canonical(session),
        "event": event,
    }


def event_for_cache_key(year: int, cache_key: str, cache_root=None) -> dict | None:
    parsed = parse_cache_key(cache_key)
    if parsed is None:
        return None
    events = _active_events(year)
    for event in events:
        if compute_cache_key_for_event(event) == cache_key:
            return {"event_name": event["event_name"], "location": _event_location(event),
                    "cache_key": cache_key, "event": event}
    exact = []
    same_place = []
    for event in events:
        keyed = compute_cache_key_for_event(event)
        if keyed is None:
            continue
        if _same_place(parsed["location"], _event_location(event)):
            same_place.append(event)
            if parse_cache_key(keyed)["date"] == parsed["date"]:
                exact.append(event)
    chosen = exact[0] if exact else (same_place[0] if len(same_place) == 1 else None)
    if chosen is not None:
        return {"event_name": chosen["event_name"], "location": _event_location(chosen),
                "cache_key": cache_key, "event": chosen}
    root = cache_root if cache_root is not None else _default_cache_root()
    entry = load_register(root, year).get("events", {}).get(cache_key)
    if entry:
        names = (entry.get("names") or {}).get("event") or []
        return {"event_name": names[0] if names else None, "location": entry.get("location"),
                "cache_key": cache_key, "event": None}
    return None


def _warn_fallback(year: int, name: str | None, location: str, cache_key: str) -> None:
    logger.warning("FALLBACK CACHE KEY %s: no %s calendar event matches location %r (event %r); "
                   "add a location alias", cache_key, year, location, name)


def locate(year: int, *, name: str | None = None, location: str | None = None,
           session_id: str | None = None, instant: datetime | None = None,
           date: str | None = None, session: str | None = None, cache_root=None) -> dict | None:
    root = cache_root if cache_root is not None else _default_cache_root()
    event, query_location, query_date = None, location, date
    register = load_register(root, year)
    candidates = _candidates(root, year, register)

    if session_id is not None:
        parsed_id = parse_session_id(session_id)
        if parsed_id is None or parsed_id[0] != int(year):
            return None
        _, key, id_session = parsed_id
        session = session or id_session
        known = event_for_cache_key(year, key, cache_root=root)
        for folder, _parsed, source in candidates:
            if folder == key:
                return _result(year, root, key, source, (known or {}).get("event"),
                               (known or {}).get("location"), None, session)
        if known is not None and known.get("event") is not None:
            event = known["event"]
        elif parse_cache_key(key) is not None:
            return _result(year, root, key, "computed", None, None, None, session)
        else:
            return None
    elif name is not None and location is None:
        event = _match_event_by_name(year, name)
        if event is None:
            folder = _pick_by_register_name(register, name)
            if folder is None:
                return None
            source = next((c[2] for c in candidates if c[0] == folder), "register")
            return _result(year, root, folder, source, None, None, None, session)
    elif instant is not None:
        event = _match_event_by_instant(year, instant)
        if event is None:
            utc_date = (instant if instant.tzinfo else instant.replace(tzinfo=timezone.utc)
                        ).astimezone(timezone.utc).date().isoformat()
            hit = next((c for c in candidates if c[1]["date"] == utc_date), None)
            if hit is None:
                return None
            return _result(year, root, hit[0], hit[2], None, None, None, session)
    elif location is not None:
        event = (_match_event_by_name_and_date(year, name, date)
                 or _match_event_by_location(year, location))
        if event is None:
            if date is not None and _valid_date(date) and sanitize_location(location):
                hit = _pick_candidate(candidates, location, date)
                if hit is not None:
                    _warn_fallback(year, name, location, hit[0])
                    return _result(year, root, hit[0], hit[2], None, location, date, session)
                key = build_cache_key(location, date)
                _warn_fallback(year, name, location, key)
                return _result(year, root, key, "computed", None, location, date, session)
            hit = _pick_candidate(candidates, location, None)
            if hit is None:
                return None
            _warn_fallback(year, name, location, hit[0])
            return _result(year, root, hit[0], hit[2], None, location, None, session)
    elif date is not None:
        event = _match_event_by_date(year, date)
        if event is None:
            hit = next((c for c in candidates if c[1]["date"] == date), None)
            if hit is None:
                return None
            return _result(year, root, hit[0], hit[2], None, None, None, session)
    else:
        return None

    computed = compute_cache_key_for_event(event)
    if computed is None:
        return None
    event_location = _event_location(event)
    hit = _pick_candidate(candidates, event_location, parse_cache_key(computed)["date"], preferred=computed)
    if hit is not None:
        return _result(year, root, hit[0], hit[2], event, event_location, hit[1]["date"], session)
    return _result(year, root, computed, "computed", event, event_location,
                   parse_cache_key(computed)["date"], session)


def ensure_event_folder(year: int, *, name: str | None = None, location: str | None = None,
                        session_id: str | None = None, instant: datetime | None = None,
                        date: str | None = None, session: str | None = None,
                        official_names=(), circuit_names=(), cache_root=None) -> dict | None:
    root = cache_root if cache_root is not None else _default_cache_root()
    found = locate(year, name=name, location=location, session_id=session_id,
                   instant=instant, date=date, session=session, cache_root=root)
    if found is None or not _safe_component(found["cache_key"]):
        return None
    folder = found["folder"]
    folder.mkdir(parents=True, exist_ok=True)
    session_folder = None
    if found["session"]:
        session_folder = folder / found["session"]
        session_folder.mkdir(exist_ok=True)
    before = load_register(root, year)
    after = json.loads(json.dumps(before))
    record_event(after, found["cache_key"], event=found["event"], official_names=official_names,
                 circuit_names=circuit_names, cache_root=root)
    if after != before or not register_path(root, year).exists():
        save_register(root, year, after)
    found = dict(found, exists=True, session_folder=session_folder)
    return found


def event_session_starts(year: int, name: str = "", location: str = "") -> list[datetime]:
    events, seen, starts = [], set(), []
    if name:
        events.append(_match_event_by_name(year, name))
    if location:
        events.append(_match_event_by_location(year, location))
    for event in events:
        if event is None or event.get("event_name") in seen:
            continue
        seen.add(event.get("event_name"))
        for session in event.get("sessions") or []:
            try:
                starts.append(_parse_iso(session["start_utc"]))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
    return starts


def ensure_live_event_folder(year: int, location: str, event_name: str | None = None,
                             now: datetime | None = None, cache_root=None,
                             session: str | None = None) -> dict | None:
    instant = now if now is not None else datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    utc_date = instant.astimezone(timezone.utc).date().isoformat()
    if location:
        return ensure_event_folder(year, name=event_name or None, location=location, date=utc_date,
                                   cache_root=cache_root, session=session)
    if event_name:
        found = ensure_event_folder(year, name=event_name, cache_root=cache_root, session=session)
        if found is None:
            found = ensure_event_folder(year, location=event_name, date=utc_date, cache_root=cache_root,
                                        session=session)
        return found
    return None
