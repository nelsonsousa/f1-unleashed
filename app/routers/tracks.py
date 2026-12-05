import asyncio
import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from app import settings
from app.config import CACHE_DIR
from app.services import document_service, event_key_service

logger = logging.getLogger(__name__)

router = APIRouter()

BUILD_TIMEOUT_SECONDS = 30


def _event_dir(year: int, cache_key: str):
    if "/" in cache_key or ".." in cache_key:
        raise HTTPException(status_code=400, detail="Bad cache_key")
    return event_key_service.event_path(CACHE_DIR, year, cache_key)


def _resolve_event_name(year: int, cache_key: str) -> str | None:
    return event_key_service.resolve_event_name_for_cache_key(year, cache_key)


def _is_buildable(year: int, event_name: str, cache_key: str | None = None) -> bool:
    if settings.fed_by_ds():
        return False
    if cache_key is not None:
        from app import main as app_main
        task = app_main._track_map_builds.get(f"{year}|{cache_key}")
        if task is not None and not task.done():
            return True
    return document_service.catalog_entry(year, event_name) is not None


def _not_built_response(year: int, cache_key: str) -> JSONResponse:
    event_name = _resolve_event_name(year, cache_key)
    buildable = bool(event_name) and _is_buildable(year, event_name, cache_key)
    if buildable:
        return JSONResponse(status_code=404, content={"detail": "not built", "buildable": True})
    return JSONResponse(status_code=404, content={
        "detail": "no source document available", "buildable": False})


@router.get("/tracks/{year}/{cache_key}/map")
def get_track_map(year: int, cache_key: str):
    svg_path = _event_dir(year, cache_key) / "trackMap.svg"
    if not svg_path.exists():
        return _not_built_response(year, cache_key)
    return FileResponse(str(svg_path), media_type="image/svg+xml")


@router.get("/tracks/{year}/{cache_key}/metadata")
def get_track_metadata(year: int, cache_key: str):
    meta_path = _event_dir(year, cache_key) / "trackMetadata.json"
    if not meta_path.exists():
        return _not_built_response(year, cache_key)
    try:
        return json.loads(meta_path.read_text())
    except (OSError, ValueError) as e:
        logger.error("Failed to read track metadata at %s: %s", meta_path, e)
        raise HTTPException(status_code=500, detail=str(e))


_CALIBRATION_REQUIRED_FIELDS = ("rotation_deg", "tx", "ty", "scale")


@router.post("/tracks/{year}/{cache_key}/calibration")
async def set_track_calibration(year: int, cache_key: str, request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Body must be a JSON object")

    missing = [f for f in _CALIBRATION_REQUIRED_FIELDS if f not in body]
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing required fields: {missing}")
    for f in _CALIBRATION_REQUIRED_FIELDS:
        if not isinstance(body[f], (int, float)) or isinstance(body[f], bool):
            raise HTTPException(status_code=400, detail=f"Field '{f}' must be numeric")

    meta_path = _event_dir(year, cache_key) / "trackMetadata.json"
    if not meta_path.exists():
        return _not_built_response(year, cache_key)

    try:
        meta = json.loads(meta_path.read_text())
    except (OSError, ValueError) as e:
        logger.error("Failed to read track metadata at %s: %s", meta_path, e)
        raise HTTPException(status_code=500, detail=str(e))

    calibration = {
        "rotation_deg": float(body["rotation_deg"]),
        "tx": float(body["tx"]),
        "ty": float(body["ty"]),
        "scale": float(body["scale"]),
        "residual_m": float(body["residual_m"]) if isinstance(body.get("residual_m"), (int, float)) else None,
        "point_count": body.get("point_count"),
        "fitted_at": datetime.now(timezone.utc).isoformat(),
        "source": "manual",
    }
    meta["calibration"] = calibration

    try:
        meta_path.write_text(json.dumps(meta, indent=2, sort_keys=False))
    except OSError as e:
        logger.error("Failed to write track metadata at %s: %s", meta_path, e)
        raise HTTPException(status_code=500, detail=str(e))

    return calibration


@router.post("/tracks/{year}/{cache_key}/build")
async def build_track_map(year: int, cache_key: str):
    from app import main as app_main

    event_dir = _event_dir(year, cache_key)
    if app_main._track_map_exists(event_dir):
        return {"status": "built"}

    task_key = f"{year}|{cache_key}"
    task = app_main._track_map_builds.get(task_key)
    if task is None or task.done():
        event_name = _resolve_event_name(year, cache_key)
        if event_name is None or not _is_buildable(year, event_name, cache_key):
            return JSONResponse(status_code=404, content={
                "detail": "no source document available", "buildable": False})
        task = app_main.get_or_start_track_map_build(year, event_name, cache_key)

    try:
        outcome = await asyncio.wait_for(asyncio.shield(task), timeout=BUILD_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        return JSONResponse(status_code=202, content={
            "detail": "build still running in background, retry to check status"})

    if outcome == "built":
        return {"status": "built"}
    if outcome == "no_document":
        return JSONResponse(status_code=404, content={
            "detail": "no source document available", "buildable": True})
    reason = app_main._track_map_build_errors.get(task_key)
    return JSONResponse(status_code=500, content={
        "detail": f"track map build failed: {reason}" if reason else "track map build failed"})
