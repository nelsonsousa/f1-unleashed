"""Metrics."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import ValidationError

from app.routers.settings import _require_json_content_type
from app.services import client_metrics

logger = logging.getLogger(__name__)

router = APIRouter()


async def _require_beacon_enabled() -> None:
    if not client_metrics.beacon_enabled():
        raise HTTPException(status_code=404, detail="Not Found")


async def _read_limited_body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > client_metrics.MAX_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Body too large")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > client_metrics.MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="Body too large")
    return bytes(body)


@router.post(
    "/metrics/client",
    status_code=204,
    dependencies=[
        Depends(_require_beacon_enabled),
        Depends(_require_json_content_type),
    ],
)
async def post_client_metrics(request: Request) -> Response:
    raw = await _read_limited_body(request)
    try:
        payload = client_metrics.parse_json_object(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise HTTPException(status_code=422, detail="Body is not valid JSON")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="Body must be a JSON object")
    try:
        record = client_metrics.ClientRecord.model_validate(payload)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Invalid record")
    if not client_metrics.limiter.allow(record.pageId):
        raise HTTPException(status_code=429, detail="Too many requests")
    client_metrics.store(record)
    return Response(status_code=204)
