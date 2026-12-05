"""Settings."""

import logging
import asyncio
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from app import config
from app import settings as settings_store

logger = logging.getLogger(__name__)

router = APIRouter()

WRITABLE_SETTINGS: dict[str, str] = {
    **dict.fromkeys((
        "debug", "teamRadioAutoplay",
        "audio.practice", "audio.qualifying", "audio.race",
        "teamRadio.practice", "teamRadio.qualifying", "teamRadio.race",
        "keepFiles.practice", "keepFiles.qualifying", "keepFiles.race",
        "ntfy.sessionLive", "ntfy.preSession", "ntfy.tokenExpiry",
        "ntfy.repeat", "ntfy.newTopicDetected",
        "metrics.clientBeacon",
    ), "bool"),
    **dict.fromkeys((
        "ntfy.preSessionLeadMinutes",
        "auth.expiryWarningHours", "auth.expiryCheckIntervalSeconds",
        "scheduler.scheduleRefreshIntervalSeconds",
        "scheduler.serverReadyGraceSeconds", "scheduler.pollDefaultSeconds",
        "scheduler.pollNearSeconds", "scheduler.pollImminentSeconds",
        "scheduler.pollErrorRecoverySeconds",
    ), "number"),
    "ntfy.webhookUrl": "string",
    "ds.key": "secret",
    **dict.fromkeys((
        "alerts.favouriteDrivers", "alerts.favouriteTeams",
        "topics.common", "topics.raceOnly",
    ), "string_list"),
}

APPLY_MODES: dict[str, str] = {
    **dict.fromkeys(WRITABLE_SETTINGS, "live"),
    "debug": "restart",
    "scheduler.serverReadyGraceSeconds": "restart",
}

SERVER_MANAGED_FIELDS = (
    "cacheDir", "_cacheDir", "_dataDir", "_dataHome", "_port", "_restartRequired")

_WRITABLE_PATHS: dict[tuple[str, ...], str] = {
    tuple(k.split(".")): v for k, v in WRITABLE_SETTINGS.items()}
_WRITABLE_GROUPS: frozenset[tuple[str, ...]] = frozenset(
    path[:i] for path in _WRITABLE_PATHS for i in range(1, len(path)))

_TYPE_WORDS = {
    "bool": "a boolean",
    "number": "a finite number",
    "string": "a string",
    "string_list": "a list of strings",
    "secret": "a key without spaces, or null",
}


def _is_number(v: Any) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    return isinstance(v, float) and math.isfinite(v)


_TYPE_CHECKS = {
    "bool": lambda v: type(v) is bool,
    "number": _is_number,
    "string": lambda v: isinstance(v, str),
    "string_list": lambda v: isinstance(v, list) and all(isinstance(i, str) for i in v),
    "secret": lambda v: v is None or (isinstance(v, str) and settings_store.valid_access_key(v.strip())),
}


def _leaf_names(value: Any, path: tuple[str, ...]) -> list[str]:
    if isinstance(value, dict) and value:
        names: list[str] = []
        for k, v in value.items():
            names.extend(_leaf_names(v, path + (k,)))
        return names
    return [".".join(path)]


def _walk_updates(node: dict, path: tuple[str, ...], not_allowed: list[str], invalid: list[str]) -> None:
    for key, value in node.items():
        p = path + (key,)
        name = ".".join(p)
        if not path and key in SERVER_MANAGED_FIELDS:
            continue
        if p in _WRITABLE_PATHS:
            tag = _WRITABLE_PATHS[p]
            if not _TYPE_CHECKS[tag](value):
                invalid.append(f"{name} must be {_TYPE_WORDS[tag]}")
        elif p in _WRITABLE_GROUPS:
            if isinstance(value, dict):
                _walk_updates(value, p, not_allowed, invalid)
            else:
                invalid.append(f"{name} must be an object")
        else:
            not_allowed.extend(_leaf_names(value, p))


async def _require_json_content_type(request: Request) -> None:
    media = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if media != "application/json":
        raise HTTPException(status_code=415, detail="Content-Type must be application/json")


REMOVED_KEYS = ("rainbowAiApiKey", "rainbowAiApiKeySet")


def _without_removed(data: dict) -> dict:
    return {k: v for k, v in data.items() if k not in REMOVED_KEYS}


def _without_secrets(data: dict) -> dict:
    ds = data.get("ds")
    if not isinstance(ds, dict):
        return {k: v for k, v in data.items() if k != "ds"}
    ds = dict(ds)
    ds["keySet"] = bool(ds.pop("key", ""))
    return {**data, "ds": ds}


def _apply_access_key(updates: dict) -> None:
    """Apply access key."""
    ds = updates.get("ds")
    if not isinstance(ds, dict) or "key" not in ds:
        return
    value = ds.pop("key")
    if value is None:
        ds["key"] = ""
    elif value.strip():
        ds["key"] = value.strip()


@router.get("/settings")
async def get_settings() -> dict:
    s = _without_secrets(_without_removed(dict(settings_store.load())))
    s["_cacheDir"] = str(config.CACHE_DIR)
    s["_dataHome"] = str(settings_store.DATA_HOME)
    s["_port"] = settings_store.instance_port()
    return s


@router.put("/settings")
async def update_settings(updates: dict[str, Any]) -> dict:
    if not isinstance(updates, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")
    not_allowed: list[str] = []
    invalid: list[str] = []
    _walk_updates(updates, (), not_allowed, invalid)
    if not_allowed:
        raise HTTPException(
            status_code=400,
            detail=("not writable through the settings API (edit settings.json directly): "
                    + ", ".join(not_allowed)))
    if invalid:
        raise HTTPException(status_code=400, detail="; ".join(invalid))
    for field in SERVER_MANAGED_FIELDS:
        updates.pop(field, None)
    _apply_access_key(updates)
    try:
        restart_keys = [k for k, mode in APPLY_MODES.items() if mode == "restart"]
        before = {k: settings_store.get(k) for k in restart_keys}
        saved = _without_secrets(_without_removed(dict(settings_store.save(updates))))
        saved["_restartRequired"] = [k for k in restart_keys if settings_store.get(k) != before[k]]
        return saved
    except Exception as e:
        logger.exception("Failed to save settings")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/team-colors")
async def get_team_colors() -> dict:
    """Get team colors."""
    s = settings_store.load()
    tc = s.get("teamColors") if isinstance(s, dict) else None
    tc = tc if isinstance(tc, dict) else {}
    by_car = tc.get("byCarNumber")
    return {
        "byCarNumber": by_car if isinstance(by_car, dict) else {},
        "default": tc.get("default", "#888888"),
    }


def _native_pick_folder() -> Optional[str]:
    """Native pick folder."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(
                ["osascript", "-e",
                 'POSIX path of (choose folder with prompt "Select F1 Unleashed cache location")'],
                capture_output=True, text=True, timeout=120)
            return (out.stdout or "").strip() or None
        if sys.platform.startswith("linux"):
            out = subprocess.run(
                ["zenity", "--file-selection", "--directory",
                 "--title=Select F1 Unleashed cache location"],
                capture_output=True, text=True, timeout=120)
            return (out.stdout or "").strip() or None
        if sys.platform == "win32":
            ps = ("Add-Type -AssemblyName System.Windows.Forms;"
                  "$d=New-Object System.Windows.Forms.FolderBrowserDialog;"
                  "if($d.ShowDialog() -eq 'OK'){$d.SelectedPath}")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=120)
            return (out.stdout or "").strip() or None
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as e:
        logger.warning(f"folder picker unavailable: {e}")
    return None


@router.post("/settings/pick-folder")
async def pick_folder() -> dict:
    return {"path": (await asyncio.to_thread(_native_pick_folder)) or ""}


def _move_cache_contents(old: Path, new: Path) -> list[str]:
    """Move cache contents."""
    moved: list[str] = []
    new.mkdir(parents=True, exist_ok=True)
    if old.stat().st_dev != new.stat().st_dev:
        need = sum(f.stat().st_size for f in old.rglob("*") if f.is_file())
        free = shutil.disk_usage(new).free
        if need > free:
            raise OSError(
                f"not enough free space at destination: need {need:,} bytes, {free:,} free")
    for child in list(old.iterdir()):
        dst = new / child.name
        if dst.exists():
            if child.is_dir():
                shutil.copytree(child, dst, dirs_exist_ok=True)
                shutil.rmtree(child)
            else:
                shutil.copy2(child, dst)
                child.unlink()
        else:
            shutil.move(str(child), str(dst))
        moved.append(child.name)
    return moved


@router.post(
    "/settings/cache-location",
    dependencies=[Depends(_require_json_content_type)])
async def set_cache_location(body: dict) -> dict:
    new_path = (body or {}).get("path", "")
    do_move = bool((body or {}).get("move", False))
    if not isinstance(new_path, str) or not new_path.strip():
        raise HTTPException(status_code=400, detail="path required")
    new = Path(new_path).expanduser()
    old = config.CACHE_DIR
    moved: list[str] = []

    new_r, old_r = new.resolve(), old.resolve()
    if new_r != old_r and (new_r.is_relative_to(old_r) or old_r.is_relative_to(new_r)):
        raise HTTPException(
            status_code=400,
            detail="cache location cannot overlap the current one (one path contains the other)")

    if do_move and old.exists() and old_r != new_r:
        try:
            moved = await asyncio.to_thread(_move_cache_contents, old, new)
        except OSError as e:
            logger.exception("cache move failed")
            raise HTTPException(status_code=500, detail=f"move failed: {e}")

    try:
        settings_store.save({"cacheDir": str(new)})
    except OSError as e:
        logger.exception("cache pointer save failed after move")
        raise HTTPException(
            status_code=500,
            detail=(f"cache files moved to {new} but saving the new location failed: {e}. "
                    "Set the cache location again once the disk issue is resolved."))
    return {"cacheDir": str(new), "moved": moved, "restartRequired": True}
