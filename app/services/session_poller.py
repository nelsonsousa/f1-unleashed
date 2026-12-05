import asyncio
import logging
from datetime import datetime, timedelta, timezone
import pandas as pd

from app import settings
from app.services import event_key_service
from app.services.calendar_service import get_event_schedule
from app.processing.file_reader import parse_scheduled_start_utc
from app.services.live_capture import live_capture
from app.services.signalr_client import F1SignalRClient

logger = logging.getLogger(__name__)

POLL_LEAD = timedelta(hours=1)
POLL_TAIL = timedelta(hours=1)
SCHEDULED_CHECK_EVERY = timedelta(minutes=15)
CALENDAR_LOOKUP = timedelta(hours=6)
PROBE_WAIT_S = 20
LISTENER_STOP_WAIT_S = 6
RETRY_REPEAT_S = 60
RETRY_FIRST_S = 1
HEALTHY_AFTER_S = 60
CAPTURE_TICK_S = 30
CONNECT_WAIT_S = 10
DEFAULT_DURATION = timedelta(minutes=60)
DURATION_BY_SESSION = {
    "FP1": timedelta(minutes=60),
    "FP2": timedelta(minutes=60),
    "FP3": timedelta(minutes=60),
    "Qualifying": timedelta(minutes=60),
    "Sprint Qualifying": timedelta(minutes=45),
    "Sprint Shootout": timedelta(minutes=45),
    "Sprint": timedelta(minutes=30),
    "Grand Prix": timedelta(minutes=120),
    "Race": timedelta(minutes=120),
}

active_capture: dict = {
    "session_id": None, "event_name": None, "session_type": None, "info": None, "end": None,
    "announced": False, "connected_announced": False, "started_at": None,
}
startup_checked: list = [False]
last_probe_at: list = [None]
listener: list = [None]
next_attempt_at: list = [None]
failures: list = [0]
start_hooks: list = []
connect_hooks: list = []
_start_lock = asyncio.Lock()
wake = asyncio.Event()


def _to_naive_utc(value) -> datetime | None:
    if value is None or pd.isna(value):
        return None
    ts = pd.to_datetime(value)
    if ts.tzinfo is not None:
        ts = ts.tz_convert("UTC").tz_localize(None)
    return ts.to_pydatetime()


def session_key(info: dict) -> str:
    return f"{info['event_name']}|{info['session_name']}|{info['start'].isoformat()}"


def window_state(now: datetime, start: datetime, end: datetime) -> str:
    if now < start - POLL_LEAD:
        return "before"
    if now > end + POLL_TAIL:
        return "after"
    return "inside"


def expected_duration(session_name: str) -> timedelta:
    duration = DURATION_BY_SESSION.get(session_name)
    if duration is None:
        logger.warning(
            f"Unknown session name {session_name!r}, using the default {DEFAULT_DURATION} duration")
        return DEFAULT_DURATION
    return duration


def calendar_sessions(now: datetime) -> list[dict]:
    schedule = get_event_schedule(now.year, include_testing=True)
    out = []
    for _, event in schedule.iterrows():
        for i in range(1, 6):
            name = event.get(f"Session{i}")
            if name is None or pd.isna(name) or str(name) == "None":
                continue
            start = _to_naive_utc(event.get(f"Session{i}DateUtc"))
            if start is None:
                start = _to_naive_utc(event.get(f"Session{i}Date"))
            if start is None:
                continue
            end = start + expected_duration(str(name))
            out.append({
                "event_name": event["EventName"],
                "session_name": str(name),
                "session_type": str(name),
                "location": event.get("Location", "") or "",
                "country": event.get("Country", "") or "",
                "start": start,
                "end": end,
            })
    return out


def in_polling_window(now: datetime, sessions: list[dict]) -> bool:
    for info in sessions:
        if info["start"] > now + CALENDAR_LOOKUP or info["end"] < now - CALENDAR_LOOKUP:
            continue
        if window_state(now, info["start"], info["end"]) == "inside":
            return True
    return False


async def _inside_window(now: datetime) -> bool:
    try:
        sessions = await asyncio.to_thread(calendar_sessions, now)
    except Exception as e:
        logger.error(f"Calendar lookup failed: {e}")
        return False
    return in_polling_window(now, sessions)


def page_for(session_type: str) -> str:
    low = (session_type or "").lower()
    if "qualifying" in low or "shootout" in low:
        return "qualifying"
    if low in ("race", "sprint"):
        return "race"
    return "practice"


def _info_from_session_info(session_info: dict) -> dict:
    meeting = session_info.get("Meeting") or {}
    country = meeting.get("Country")
    start_utc = parse_scheduled_start_utc(session_info)
    if start_utc is None:
        logger.warning("SessionInfo has no usable StartDate/GmtOffset; using the current time for the folder date")
        start_utc = datetime.now(timezone.utc)
    return {
        "event_name": meeting.get("Name") or "",
        "session_name": session_info.get("Name") or session_info.get("Type") or "",
        "location": meeting.get("Location") or "",
        "country": country.get("Name", "") if isinstance(country, dict) else (country or ""),
        "start_utc": start_utc,
    }


def _calendar_info(now: datetime) -> dict | None:
    best = None
    for item in calendar_sessions(now):
        if window_state(now, item["start"], item["end"]) != "inside":
            continue
        gap = abs((item["start"] - now).total_seconds())
        if best is None or gap < best[0]:
            best = (gap, item)
    if best is None:
        return None
    item = best[1]
    return {
        "event_name": item["event_name"],
        "session_name": item["session_name"],
        "location": item["location"],
        "country": item["country"],
        "start_utc": item["start"].replace(tzinfo=timezone.utc),
    }


async def _capture_info(now: datetime, session_info) -> dict | None:
    try:
        info = await asyncio.to_thread(_calendar_info, now)
    except Exception as e:
        logger.error(f"Calendar lookup failed: {e}")
        info = None
    if info is None and isinstance(session_info, dict):
        info = _info_from_session_info(session_info)
    return info


async def _start_capture(info: dict) -> bool:
    start_utc = info["start_utc"]
    folder = event_key_service.ensure_live_event_folder(
        start_utc.year, info["location"], info["event_name"], now=start_utc, session=info["session_name"])
    if folder is None:
        logger.error(
            f"No cache folder can be resolved "
            f"(location {info['location']!r}, event {info['event_name']!r}); capture not started")
        return False
    folder_name = folder.get("session") or info["session_name"]
    placeholder_type = folder_name
    session_id, started = await live_capture.start_live(
        year=start_utc.year,
        cache_key=folder["cache_key"],
        session_type=placeholder_type,
        session_name=folder_name,
    )
    if not started:
        return False
    key = f"{info['event_name']}|{info['session_name']}|{start_utc.replace(tzinfo=None).isoformat()}"
    live_info = {
        "is_live": True,
        "event_name": folder["event_name"] or info["event_name"],
        "session_name": folder_name,
        "location": info["location"],
        "country": info["country"],
        "cache_key": folder["cache_key"],
        "start": start_utc.replace(tzinfo=None).isoformat() + "Z",
        "key": key,
    }
    active_capture.update({
        "session_id": session_id,
        "event_name": info["event_name"],
        "session_type": placeholder_type,
        "info": live_info,
        "end": None,
        "announced": False,
        "connected_announced": False,
        "started_at": datetime.now(timezone.utc).replace(tzinfo=None),
    })
    logger.info(f"ArchiveStatus Generating: capture {session_id} for {key}")
    return True


def clear_active() -> None:
    active_capture.update({"session_id": None, "event_name": None, "session_type": None,
                           "info": None, "end": None, "announced": False,
                           "connected_announced": False, "started_at": None})


def probe_state() -> dict | None:
    client = listener[0]
    if client is None:
        return None
    if not client.is_alive:
        listener[0] = None
        return None
    return {"status": client.archive_status, "session_info": client.session_info,
            "connected": client.is_connected}


async def _stop_listener() -> None:
    client, listener[0] = listener[0], None
    if client is not None:
        try:
            await asyncio.to_thread(client.stop)
        except Exception as e:
            logger.error(f"Failed to stop the ArchiveStatus listener: {e}")


async def probe_archive(keep_alive: bool) -> dict:
    await _stop_listener()
    client = F1SignalRClient(cache_path=None, timeout=0, keep_alive=keep_alive)
    client.on_change = wake.set
    loop = asyncio.get_running_loop()
    client.start(loop)
    deadline = loop.time() + PROBE_WAIT_S
    while loop.time() < deadline:
        status = client.archive_status
        if status in ("Complete", "Generating"):
            break
        if not client.is_alive:
            break
        await asyncio.sleep(0.2)
    status = client.archive_status
    session_info = client.session_info
    if status is not None and keep_alive:
        listener[0] = client
    else:
        await asyncio.to_thread(client.stop)
    return {"status": status, "session_info": session_info if status == "Generating" else None}


def connection_status() -> str | None:
    state = live_capture.signalr_state()
    watching = probe_state() or {}
    if state["session_live"] or (watching.get("connected") and watching.get("status") == "Generating"):
        return "LIVE"
    if state["connected"] or watching.get("connected"):
        return "Connected (awaiting session start)"
    return None


async def _run_hooks(hooks, payload) -> None:
    for hook in list(hooks):
        try:
            await hook(payload)
        except Exception as e:
            logger.error(f"Hook failed: {e}")


async def _announce(sid: str) -> None:
    state = live_capture.signalr_state()
    if state["connected"] and not active_capture.get("connected_announced"):
        active_capture["connected_announced"] = True
        await _run_hooks(connect_hooks, dict(active_capture["info"]))
    if state["session_live"] and not active_capture.get("announced"):
        active_capture["announced"] = True
        live_info = dict(active_capture["info"])
        live_info["session_type"] = live_capture.get_session_type(sid)
        live_info["page"] = page_for(live_info["session_type"])
        logger.info(f"Scheduled session detected on the stream: {live_info['key']}")
        await _run_hooks(start_hooks, live_info)


async def _run_probe(keep_alive: bool, now: datetime) -> dict:
    last_probe_at[0] = now
    try:
        result = await probe_archive(keep_alive)
    except Exception as e:
        logger.error(f"ArchiveStatus probe failed: {e}")
        return {"status": None, "session_info": None}
    return result if isinstance(result, dict) else {"status": None, "session_info": None}


async def check_now(now: datetime | None = None) -> dict:
    async with _start_lock:
        now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        state = live_capture.signalr_state()
        watching = probe_state()
        if (watching and watching.get("connected")) or state["connected"] or state["session_live"] \
                or active_capture["session_id"]:
            return {"capturing": bool(active_capture["session_id"]), "available": True,
                    "reason": _state_text(state, already=bool(active_capture["session_id"])),
                    "session": (active_capture["info"] or {}).get("key"),
                    "status": connection_status()}
        result = await _run_probe(False, now)
        status = result.get("status")
        if status is None:
            return {"available": False, "capturing": False,
                    "reason": "live timing could not be reached", "session": None}
        if status != "Generating":
            return {"available": False, "capturing": False,
                    "reason": "no session is live (ArchiveStatus Complete)", "session": None}
        started = await _start_from_session_info(result.get("session_info"))
        if not started:
            return {"available": False, "capturing": False, "reason": "capture could not be started",
                    "session": None}
        state = {"connected": False, "session_live": False}
        for _ in range(max(1, int(CONNECT_WAIT_S * 2))):
            state = live_capture.signalr_state()
            if state["connected"]:
                break
            await asyncio.sleep(0.5)
        if state["connected"]:
            await asyncio.sleep(1)
            state = live_capture.signalr_state()
        return {"capturing": True, "available": state["connected"], "reason": _state_text(state),
                "session": (active_capture["info"] or {}).get("key")}


async def _start_from_session_info(session_info, now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    info = await _capture_info(now, session_info)
    if info is None:
        logger.error("ArchiveStatus is Generating but no calendar session or SessionInfo is known; capture not started")
        return False
    try:
        return await _start_capture(info)
    except Exception as e:
        logger.error(f"Failed to start live capture: {e}")
        return False


def _state_text(state: dict, already: bool = False) -> str:
    prefix = "capture already running, " if already else ""
    if not state["connected"]:
        return prefix + "not connected yet, retrying"
    if state["session_live"]:
        return prefix + "connected, session is live"
    return prefix + "connected, awaiting session start"


def _note_failure(now: datetime) -> float:
    failures[0] += 1
    if failures[0] == 1:
        next_attempt_at[0] = None
        return RETRY_FIRST_S
    next_attempt_at[0] = now + timedelta(seconds=RETRY_REPEAT_S)
    return RETRY_REPEAT_S


async def _end_capture(sid: str, now: datetime) -> None:
    try:
        await live_capture.stop(sid)
    except Exception:
        pass
    clear_active()
    await _stop_listener()
    last_probe_at[0] = None


async def tick(now: datetime | None = None) -> float | None:
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    sid = active_capture["session_id"]
    if sid:
        try:
            status = live_capture.get_status(sid)["status"]
        except (ValueError, KeyError):
            status = "error"
        watching = probe_state() or {}
        complete = ((live_capture.archive_complete() or watching.get("status") == "Complete")
                    and not live_capture.audio_holding())
        if complete or status in ("error", "completed"):
            await _end_capture(sid, now)
            if not complete:
                logger.warning(f"Capture {sid} ended abnormally (status {status}); retrying")
                return _note_failure(now)
            failures[0] = 0
            return None
        started = active_capture.get("started_at")
        if started is not None and (now - started).total_seconds() >= HEALTHY_AFTER_S:
            failures[0] = 0
        await _announce(sid)
        return CAPTURE_TICK_S
    if next_attempt_at[0] is not None and now < next_attempt_at[0]:
        return min(RETRY_REPEAT_S, max(1.0, (next_attempt_at[0] - now).total_seconds()))
    if live_capture.signalr_state()["connected"]:
        return None
    session_info: dict | None = None
    watching = probe_state()
    if watching is not None:
        if watching["status"] == "Generating":
            session_info = watching["session_info"] or {}
        elif not await _inside_window(now):
            await _stop_listener()
            return None
        else:
            return None
    if session_info is None:
        if not startup_checked[0]:
            keep_alive = await _inside_window(now)
        else:
            if last_probe_at[0] is not None and now - last_probe_at[0] < SCHEDULED_CHECK_EVERY:
                return None
            if not await _inside_window(now):
                return None
            keep_alive = True
        startup_checked[0] = True
        result = await _run_probe(keep_alive, now)
        if result.get("status") != "Generating":
            return None
        session_info = result.get("session_info") or {}
    started = await _start_from_session_info(session_info, now)
    if started:
        next_attempt_at[0] = None
        return CAPTURE_TICK_S
    return _note_failure(now)
