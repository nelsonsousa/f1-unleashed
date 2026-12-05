import asyncio
import logging

import httpx
import websockets
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask
from typing import Optional

from app.services import gui_login
from app.services.auth_service import auth_service

router = APIRouter()

logger = logging.getLogger("f1u.auth_router")

_proxy_client = httpx.AsyncClient()


class AuthStatusResponse(BaseModel):
    is_authenticated: bool
    subscription_status: Optional[str] = None
    subscribed_product: Optional[str] = None
    expires_at: Optional[str] = None
    expires_in_hours: Optional[float] = None
    expires_in_days: Optional[float] = None
    expiring_soon: bool = False
    error: Optional[str] = None


class LogoutResponse(BaseModel):
    success: bool
    message: Optional[str] = None
    error: Optional[str] = None


class BrowserLoginResponse(BaseModel):
    success: bool
    attempt_id: Optional[str] = None
    novnc_url: Optional[str] = None
    error: Optional[str] = None


class BrowserLoginStatusResponse(BaseModel):
    status: str
    is_authenticated: Optional[bool] = None
    error: Optional[str] = None


@router.get("/status", response_model=AuthStatusResponse)
def get_auth_status():
    status = auth_service.get_status()
    return AuthStatusResponse(
        is_authenticated=status.is_authenticated,
        subscription_status=status.subscription_status,
        subscribed_product=status.subscribed_product,
        expires_at=status.expires_at,
        expires_in_hours=round(status.expires_in_hours, 2) if status.expires_in_hours else None,
        expires_in_days=round(status.expires_in_days, 2) if status.expires_in_days else None,
        expiring_soon=status.expiring_soon,
        error=status.error
    )


@router.post(
    "/browser-login", response_model=BrowserLoginResponse)
async def browser_login():
    try:
        result = await gui_login.start_attempt()
    except gui_login.AttemptInProgress as e:
        logger.warning("browser-login: refused, %s", e)
        return JSONResponse(
            status_code=409,
            content=BrowserLoginResponse(success=False, error=str(e)).model_dump())
    except Exception as e:
        logger.error("browser-login: failed to start GUI login attempt: %s", e)
        return BrowserLoginResponse(success=False, error=str(e))

    attempt_id = result["attempt_id"]
    prefix = result["vnc_path_prefix"]
    novnc_url = (
        f"{prefix}/vnc.html"
        f"?autoconnect=true&resize=scale&path=websockify"
    )
    return BrowserLoginResponse(success=True, attempt_id=attempt_id, novnc_url=novnc_url)


@router.get("/browser-login/{attempt_id}/status", response_model=BrowserLoginStatusResponse)
def browser_login_status(attempt_id: str):
    status = gui_login.get_status(attempt_id)
    if status is None:
        return BrowserLoginStatusResponse(status="not_found")

    is_authenticated = None
    if status["status"] == "success":
        is_authenticated = auth_service.is_authenticated()

    return BrowserLoginStatusResponse(
        status=status["status"],
        is_authenticated=is_authenticated,
        error=status["error"],
    )


@router.delete("/browser-login/{attempt_id}")
async def cancel_browser_login(attempt_id: str):
    cancelled = await gui_login.cancel_attempt(attempt_id)
    if not cancelled:
        raise HTTPException(status_code=404, detail="Unknown login attempt")
    return {"success": True}


@router.delete("/browser-login")
async def cancel_live_browser_login():
    if not await gui_login.cancel_live_attempt():
        raise HTTPException(status_code=404, detail="No open login window to close")
    return {"success": True}


@router.websocket("/vnc/{attempt_id}/websockify")
async def vnc_websocket_proxy(websocket: WebSocket, attempt_id: str):
    port = gui_login.get_ws_port(attempt_id)
    if port is None:
        await websocket.close(code=4004)
        return
    claim = gui_login.claim_viewer(attempt_id)
    if claim is None:
        await websocket.close(code=4009)
        return
    try:
        await _proxy_vnc_session(websocket, attempt_id, *claim)
    finally:
        gui_login.release_viewer(attempt_id)


async def _proxy_vnc_session(websocket: WebSocket, attempt_id: str, port: int, token: str):
    requested = websocket.headers.get("sec-websocket-protocol", "")
    subprotocol = "binary" if "binary" in requested else None
    await websocket.accept(subprotocol=subprotocol)

    uri = f"ws://127.0.0.1:{port}/websockify?token={token}"
    try:
        async with websockets.connect(uri, subprotocols=["binary"]) as upstream:

            async def client_to_upstream():
                try:
                    while True:
                        message = await websocket.receive()
                        if message["type"] == "websocket.disconnect":
                            break
                        data = message.get("bytes")
                        if data is not None:
                            await upstream.send(data)
                        else:
                            text = message.get("text")
                            if text is not None:
                                await upstream.send(text)
                except WebSocketDisconnect:
                    pass
                finally:
                    await upstream.close()

            async def upstream_to_client():
                try:
                    async for message in upstream:
                        if isinstance(message, (bytes, bytearray)):
                            await websocket.send_bytes(message)
                        else:
                            await websocket.send_text(message)
                except websockets.exceptions.ConnectionClosed:
                    pass
                finally:
                    try:
                        await websocket.close()
                    except RuntimeError:
                        pass

            await asyncio.gather(client_to_upstream(), upstream_to_client())
    except OSError as e:
        logger.warning("vnc proxy: could not connect to local websockify for "
                        "attempt %s: %s", attempt_id, e)
        try:
            await websocket.close(code=1011)
        except RuntimeError:
            pass


@router.get("/vnc/{attempt_id}/{path:path}")
async def vnc_http_proxy(attempt_id: str, path: str, request: Request):
    port = gui_login.get_ws_port(attempt_id)
    if port is None:
        raise HTTPException(status_code=404, detail="Unknown or expired login attempt")

    url = f"http://127.0.0.1:{port}/{path}"
    upstream_request = _proxy_client.build_request(
        "GET", url, params=request.query_params)
    try:
        upstream_response = await _proxy_client.send(upstream_request, stream=True)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"noVNC proxy upstream error: {e}")

    return StreamingResponse(
        upstream_response.aiter_raw(),
        status_code=upstream_response.status_code,
        media_type=upstream_response.headers.get("content-type"),
        background=BackgroundTask(upstream_response.aclose),
    )


@router.post(
    "/logout", response_model=LogoutResponse)
def logout():
    result = auth_service.logout()
    return LogoutResponse(**result)
