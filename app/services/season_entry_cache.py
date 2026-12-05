"""Season entry cache."""

import json
from pathlib import Path

from app import config
from app.services.event_key_service import season_path

_STORE_FILE = "seasonEntryList.json"

_DRIVER_FIELDS = ("tla", "name", "team", "colour", "number")
_TEAM_FIELDS = ("name", "colour")


def _store_path(year) -> Path:
    return season_path(config.CACHE_DIR, year) / _STORE_FILE


def _load_store(year) -> dict:
    try:
        with open(_store_path(year)) as f:
            store = json.load(f)
    except (FileNotFoundError, ValueError):
        store = {}
    store.setdefault("drivers", {})
    store.setdefault("teams", {})
    return store


def _save_store(year, store: dict) -> None:
    path = _store_path(year)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(store, f, indent=2, sort_keys=True)


def _merge_fields(cur: dict, fields: dict, allowed: tuple) -> bool:
    changed = False
    for f in allowed:
        v = fields.get(f)
        if v and cur.get(f) != v:
            cur[f] = v
            changed = True
    return changed


def update_driver(year, number: str, fields: dict) -> bool:
    """Update driver."""
    store = _load_store(year)
    cur = store["drivers"].setdefault(str(number), {})
    changed = _merge_fields(cur, fields, _DRIVER_FIELDS)
    if changed:
        _save_store(year, store)
    return changed


def get_driver(year, number: str) -> dict | None:
    return _load_store(year)["drivers"].get(str(number))


def update_team(year, name: str, fields: dict) -> bool:
    store = _load_store(year)
    cur = store["teams"].setdefault(str(name), {})
    changed = _merge_fields(cur, fields, _TEAM_FIELDS)
    if changed:
        _save_store(year, store)
    return changed


def get_team(year, name: str) -> dict | None:
    return _load_store(year)["teams"].get(str(name))
