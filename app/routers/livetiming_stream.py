"""Livetiming stream."""

import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.processing.session import session_manager
from app.services import event_key_service
from app.utils import comm_log

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/livetiming")

_cleanup_tasks: set = set()


def _trigger_track_map_on_demand(session_name: str) -> None:
    parsed = event_key_service.parse_session_id(session_name)
    if parsed is None:
        return
    year, cache_key, _session = parsed
    event_name = event_key_service.resolve_event_name_for_cache_key(year, cache_key)
    if event_name is None:
        return

    from app import main as app_main
    asyncio.create_task(
        app_main._ensure_track_map_on_demand(year, event_name, cache_key))


def _track_build_running(session_name: str) -> bool | None:
    parsed = event_key_service.parse_session_id(session_name)
    if parsed is None:
        return None
    year, cache_key, _session = parsed
    from app import main as app_main
    return app_main.track_map_build_running(year, cache_key)


def _track_build_state(session_name: str) -> str | None:
    parsed = event_key_service.parse_session_id(session_name)
    if parsed is None:
        return None
    year, cache_key, _session = parsed
    from app import main as app_main
    if app_main.track_map_build_running(year, cache_key):
        return "building"
    event_name = event_key_service.resolve_event_name_for_cache_key(year, cache_key)
    return app_main.track_map_client_state(year, cache_key, event_name)


async def _send_track_build_state(websocket: WebSocket, state: str) -> None:
    await websocket.send_text(json.dumps(
        {"topic": "trackMapBuild", "data": {"state": state}}))


@router.websocket("/ws/{session_name:path}")
async def websocket_session(websocket: WebSocket, session_name: str, mode: str = ""):
    await websocket.accept()
    client_id = None

    try:
        sent = None
        if _track_build_running(session_name):
            sent = "building"
            await _send_track_build_state(websocket, sent)
        engine = await session_manager.get_or_create(session_name, live=(mode == "live"))
        if sent == "building" and _track_build_running(session_name) is False:
            sent = "idle"
            await _send_track_build_state(websocket, sent)
        client_id = await engine.add_client(websocket, start_at_zero=(mode == "start"))
        current = _track_build_state(session_name)
        if current is not None and sent != current:
            await _send_track_build_state(websocket, current)
        _trigger_track_map_on_demand(session_name)

        while True:
            try:
                text = await websocket.receive_text()
                comm_log.log("in", client_id, text)
                cmd = json.loads(text)
            except json.JSONDecodeError:
                logger.warning(f"Invalid JSON from client {client_id}")
                continue
            if not isinstance(cmd, dict):
                logger.warning(f"Ignoring non-object command from client {client_id}: {cmd!r}")
                continue
            cmd["_ws"] = websocket
            await engine.handle_command(cmd)

    except WebSocketDisconnect:
        pass
    except ValueError as e:
        try:
            await websocket.send_text(json.dumps({
                "topic": "error",
                "data": {"message": str(e)},
            }))
            await websocket.close()
        except Exception:
            pass
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        if client_id is not None:
            engine.remove_client(client_id)
            t = asyncio.create_task(_delayed_cleanup(session_name))
            _cleanup_tasks.add(t)
            t.add_done_callback(_cleanup_tasks.discard)


async def _delayed_cleanup(session_name: str, delay: float = 30.0):
    """Delayed cleanup."""
    await asyncio.sleep(delay)
    await session_manager.cleanup_empty()
