import json
import logging

from fastapi import APIRouter, HTTPException, Request

from app.services import telemetry

logger = logging.getLogger(__name__)
router = APIRouter()

_MAX_BYTES = 8 * 1024 * 1024


@router.get("/telemetry/status")
async def telemetry_status() -> dict:
    return {"enabled": telemetry.enabled(), "dir": str(telemetry.TELEMETRY_DIR)}


@router.post("/telemetry/audio-timeline")
async def post_audio_timeline(session: str, request: Request) -> dict:
    """Post audio timeline."""
    if not telemetry.enabled():
        raise HTTPException(status_code=403, detail="telemetry disabled (enable the 'telemetry' setting)")
    body = await request.body()
    if len(body) > _MAX_BYTES:
        raise HTTPException(status_code=413, detail="timeline too large")
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="body must be JSON")
    path = telemetry.save_client_timeline(session, payload)
    logger.info("telemetry: saved client timeline %s", path.name)
    return {"saved": path.name}
