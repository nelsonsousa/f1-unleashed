import json
import logging
import asyncio
import os
import shutil
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates
from app import parse_alerts
from app import settings
from app.routers import livetiming, livetiming_stream, process as process_router, auth, races, weather, settings as settings_router, telemetry as telemetry_router, tracks, metrics as metrics_router
from app.logging_config import client_log_level, setup_logging
from app.version import get_version, check_latest_release
from app.services.auth_service import auth_service
from app.services.f1_service import get_event_schedule
from app.services import document_service
from app.services import calendar_service
from app.services import event_key_service
from app.services import session_poller
from app.services.trackmap_pure.build_track_map import build_track_map
from app.config import CACHE_DIR, TMP_DIR
from app.services.live_capture import live_capture, kill_orphan_ffmpeg
from app.processing.normal_projection import projection_backend
from app.processing.session import session_manager
from app.services.weather_radar import radar_capture
from app.services.weather_forecast import forecast_capture

setup_logging()
logger = logging.getLogger(__name__)
projection_backend()

_active_live_capture: dict = session_poller.active_capture

_sent_notifications: set = set()


from app.notifications import send_notification


def _sched_num(key: str, default):
    val = settings.get(f"scheduler.{key}", default)
    try:
        return type(default)(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def _adaptive_poll_seconds(hours_until_next_session) -> float:
    if hours_until_next_session is None:
        return _sched_num("pollDefaultSeconds", 60 * 60)
    if hours_until_next_session <= 1:
        return _sched_num("pollImminentSeconds", 60)
    if hours_until_next_session <= 2:
        return _sched_num("pollNearSeconds", 5 * 60)
    return _sched_num("pollDefaultSeconds", 60 * 60)


def _login_milestones_hours() -> list:
    default = [24, 12, 6, 3, 2, 1]
    val = settings.get("scheduler.loginMilestonesHours", default)
    if not isinstance(val, list) or not val:
        return default
    try:
        return sorted((float(x) for x in val), reverse=True)
    except (TypeError, ValueError):
        return default


async def _notify_live(title: str, message: str, priority: str = "default",
                       tags: str = "formula1") -> None:
    if not settings.get("ntfy.sessionLive", True):
        return
    await asyncio.to_thread(send_notification, title, message, priority=priority, tags=tags)


async def _on_connected(live_info: dict) -> None:
    await _notify_live(
        "F1 Live: connected",
        f"Connected to F1 live timing for {live_info['event_name']} - {live_info['session_name']}. "
        f"Waiting for the session to start.",
        priority="default", tags="satellite,formula1")


async def _on_session_info(data: dict, first: bool) -> None:
    info = session_poller.active_capture.get("info") or {}
    parts = [f"{k}={data[k]}" for k in ("Key", "Type", "Name", "StartDate", "EndDate") if k in data]
    detail = ", ".join(parts) if parts else "fields: " + ", ".join(sorted(data.keys())[:6])
    await _notify_live(
        "F1 Live: session detected" if first else "F1 Live: session info updated",
        f"{info.get('event_name', '')} - {detail}",
        priority="urgent" if first else "default", tags="checkered_flag,formula1")


async def _on_capture_started(live_info: dict) -> None:
    asyncio.create_task(_ensure_track_map_on_demand(
        datetime.now(timezone.utc).year, live_info["event_name"], live_info["cache_key"]))


session_poller.start_hooks.append(_on_capture_started)
session_poller.connect_hooks.append(_on_connected)
live_capture.session_info_listeners.append(_on_session_info)


async def live_session_monitor():
    import aiohttp

    api_base = f"http://localhost:{settings.instance_port()}/api/v1"

    last_schedule_refresh = 0
    cached_next_session = None

    await asyncio.sleep(_sched_num("serverReadyGraceSeconds", 5))

    while True:
        try:
            try:
                now_utc = datetime.now(timezone.utc)
                async with aiohttp.ClientSession() as http_session:

                    schedule_refresh_interval = _sched_num("scheduleRefreshIntervalSeconds", 60 * 60)
                    sched_elapsed = (now_utc.timestamp() - last_schedule_refresh) \
                        if last_schedule_refresh else schedule_refresh_interval + 1

                    if sched_elapsed >= schedule_refresh_interval:
                        last_schedule_refresh = now_utc.timestamp()
                        async with http_session.get(
                            f"{api_base}/schedule/next-session"
                        ) as resp:
                            if resp.status == 200:
                                data = await resp.json()
                                date_str = data.get("session_date")
                                if date_str:
                                    cached_next_session = {
                                        "event_name": data.get("event_name", "Unknown"),
                                        "session_type": data.get("session_type", "Unknown"),
                                        "session_date": datetime.fromisoformat(date_str).replace(tzinfo=timezone.utc),
                                        "is_testing": data.get("is_testing", False),
                                    }

                    if cached_next_session and settings.get("ntfy.preSession", True):
                        s = cached_next_session
                        hours_until = (s["session_date"] - now_utc).total_seconds() / 3600
                        lead_min = float(settings.get("ntfy.preSessionLeadMinutes", 60) or 60)
                        mins_until = hours_until * 60

                        if 0 < mins_until <= lead_min:
                            notify_key = f"{s['event_name']}_{s['session_type']}_presession"
                            if notify_key not in _sent_notifications:
                                await asyncio.to_thread(
                                    send_notification,
                                    "F1 Session Starting Soon",
                                    f"{s['event_name']} - {s['session_type']} starts in {int(mins_until)} minutes",
                                    priority="high",
                                    tags="clock,formula1",
                                )
                                _sent_notifications.add(notify_key)

                    LOGIN_MILESTONES = _login_milestones_hours()

                    if cached_next_session and settings.get("ntfy.tokenExpiry", True):
                        s = cached_next_session
                        hours_until = (s["session_date"] - now_utc).total_seconds() / 3600

                        if 0 < hours_until <= 24:
                            milestone = None
                            for m in LOGIN_MILESTONES:
                                if hours_until <= m:
                                    milestone = m

                            if milestone is not None:
                                notify_key = f"{s['event_name']}_{s['session_type']}_login_{milestone}h"
                                if notify_key not in _sent_notifications:
                                    auth_status = auth_service.get_status()

                                    if not auth_status.is_authenticated:
                                        await asyncio.to_thread(
                                            send_notification,
                                            "F1 Login Required",
                                            f"{s['event_name']} - {s['session_type']} in {hours_until:.0f}h.\n\nNot logged in. Please log in to capture live timing.",
                                            priority="urgent" if hours_until <= 3 else "high",
                                            tags="warning,formula1",
                                        )
                                        _sent_notifications.add(notify_key)
                                    elif (auth_status.expires_in_hours is not None
                                          and auth_status.expires_in_hours <= hours_until + 6):
                                        if auth_status.expires_in_hours < hours_until:
                                            msg = f"{s['event_name']} - {s['session_type']} in {hours_until:.0f}h.\n\nToken expires in {auth_status.expires_in_hours:.0f}h — before the session. Please re-login."
                                        else:
                                            msg = f"{s['event_name']} - {s['session_type']} in {hours_until:.0f}h.\n\nToken expires in {auth_status.expires_in_hours:.0f}h. Please re-login."
                                        await asyncio.to_thread(
                                            send_notification,
                                            "F1 Login Expiring",
                                            msg,
                                            priority="urgent" if hours_until <= 3 else "high",
                                            tags="warning,formula1",
                                        )
                                        _sent_notifications.add(notify_key)

            except aiohttp.ClientError as e:
                logger.debug(f"Could not check for live session: {e}")

            hours_until_next = None
            if cached_next_session:
                hours_until_next = (cached_next_session["session_date"] - datetime.now(timezone.utc)).total_seconds() / 3600
            await asyncio.sleep(_adaptive_poll_seconds(hours_until_next))

        except asyncio.CancelledError:
            logger.info("Live session monitor stopped")
            break
        except Exception as e:
            logger.error(f"Error in live session monitor: {e}")
            await asyncio.sleep(_sched_num("pollErrorRecoverySeconds", 60))


async def session_poll_loop():
    await asyncio.sleep(_sched_num("serverReadyGraceSeconds", 5))
    while True:
        try:
            had_capture = bool(_active_live_capture["session_id"])
            session_poller.wake.clear()
            poll_sleep = await session_poller.tick()
            if had_capture and not _active_live_capture["session_id"]:
                _sent_notifications.clear()
        except asyncio.CancelledError:
            logger.info("Session poll loop stopped")
            raise
        except Exception as e:
            logger.error(f"Session poll failed: {e}")
            poll_sleep = None
        try:
            await asyncio.wait_for(
                session_poller.wake.wait(),
                poll_sleep if poll_sleep is not None else _sched_num("pollImminentSeconds", 60))
        except asyncio.TimeoutError:
            pass


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write_atomic(path: Path, data: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(data)
    os.replace(tmp, path)


def _build_track_map_sync(year: int, event_name: str, pdf_path: str,
                           page_number: int, event_dir: Path,
                           location: str | None = None) -> None:
    with parse_alerts.about(f"{year} {event_name}", Path(pdf_path).name):
        try:
            svg_text, new_meta = build_track_map(pdf_path, location)
        except Exception as e:
            parse_alerts.report(getattr(e, "pdf_stage", "build_track_map"), e, exc_info=True, log=logger)
            error = RuntimeError(
                f"track map build failed for {year} {event_name}: {type(e).__name__}: {e}")
            error.parse_reported = True
            raise error from e

    existing_meta = _read_json(event_dir / "trackMetadata.json")
    if existing_meta is not None and isinstance(existing_meta.get("calibration"), dict):
        new_meta["calibration"] = existing_meta["calibration"]
    if existing_meta is not None and "band_m" in existing_meta:
        new_meta["band_m"] = existing_meta["band_m"]

    event_dir.mkdir(parents=True, exist_ok=True)
    _write_atomic(event_dir / "trackMap.svg", svg_text)
    _write_atomic(event_dir / "trackMetadata.json", json.dumps(new_meta, indent=2, sort_keys=False))
    logger.info("Track map built for %s %s -> %s", year, event_name, event_dir)


def _record_track_source_url(event_dir: Path, url: str | None) -> None:
    meta = _read_json(event_dir / "trackMetadata.json")
    if url and meta is not None and isinstance(meta.get("track_source"), dict):
        meta["track_source"]["url"] = url
        _write_atomic(event_dir / "trackMetadata.json", json.dumps(meta, indent=2, sort_keys=False))


async def _build_track_map_for_event(year: int, event_name: str, pdf_path: str, page_number: int) -> None:
    info = event_key_service.ensure_event_folder(year, name=event_name)
    if info is None:
        logger.warning(
            "Track map build skipped for %s %s: event not found in calendar",
            year, event_name)
        return
    event_dir = info["folder"]
    location = info.get("location")
    await asyncio.to_thread(
        _build_track_map_sync, year, event_name, pdf_path, page_number, event_dir, location)


_track_map_builds: dict = {}
_track_map_late_builds: dict = {}
_track_map_build_errors: dict = {}
_track_map_build_failed_at: dict = {}


def _track_map_exists(event_dir: Path) -> bool:
    return (event_dir / "trackMap.svg").exists() and (event_dir / "trackMetadata.json").exists()


_track_map_calendar_poll_failures = 0
_track_map_fia_poll_failures = 0

CALENDAR_POLL_MARGIN_SECONDS = 1


class CalendarPollDecision(NamedTuple):
    sleep_seconds: float
    within_24h: bool


class TrackMapNotice(NamedTuple):
    year: int
    event_name: str
    cache_key: str
    session_start: datetime


class TrackMapNoticeState:
    def __init__(self):
        self.current = None
        self._changed = asyncio.Event()

    def publish(self, notice):
        old = self.current
        self.current = notice
        if _notice_identity(old) != _notice_identity(notice):
            self._changed.set()

    def clear(self):
        self.publish(None)

    def snapshot(self):
        self._changed = asyncio.Event()
        return self.current

    async def wait_change(self, timeout=None):
        try:
            async with asyncio.timeout(timeout):
                await self._changed.wait()
        except TimeoutError:
            pass


def _notice_identity(notice):
    if notice is None:
        return None
    return (notice.year, notice.event_name, notice.cache_key)


_track_map_notice = TrackMapNoticeState()


class CalendarChangeSignal:
    def __init__(self):
        self._loop = None
        self._event = None

    def bind(self):
        self._loop = asyncio.get_running_loop()
        self._event = asyncio.Event()

    def unbind(self):
        self._loop = None
        self._event = None

    def notify(self):
        loop, event = self._loop, self._event
        if loop is None or event is None:
            return
        try:
            loop.call_soon_threadsafe(event.set)
        except RuntimeError:
            pass

    def clear(self):
        if self._event is not None:
            self._event.clear()

    async def sleep(self, seconds):
        sleeper = asyncio.ensure_future(asyncio.sleep(seconds))
        waker = asyncio.ensure_future(self._event.wait())
        try:
            done, _ = await asyncio.wait({sleeper, waker}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in (sleeper, waker):
                task.cancel()


_calendar_changed = CalendarChangeSignal()


def _next_poll_instant(now, next_session_start):
    candidate = now.replace(
        hour=next_session_start.hour, minute=next_session_start.minute,
        second=next_session_start.second, microsecond=next_session_start.microsecond)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def _calendar_poll_decision(now, next_session_start, cap_seconds, hourly_seconds):
    if next_session_start is None:
        return CalendarPollDecision(cap_seconds, False)
    if next_session_start - now <= document_service.TWENTY_FOUR_HOURS:
        return CalendarPollDecision(hourly_seconds, True)
    wait = (_next_poll_instant(now, next_session_start) - now).total_seconds()
    return CalendarPollDecision(
        min(cap_seconds, wait + CALENDAR_POLL_MARGIN_SECONDS), False)


def _fia_poll_should_attempt(notice, files_exist):
    return notice is not None and not files_exist


async def track_map_calendar_poll_task():
    await asyncio.sleep(_sched_num("serverReadyGraceSeconds", 5))

    signal = _calendar_changed
    signal.bind()
    calendar_service.add_change_listener(signal.notify)
    try:
        await _run_track_map_calendar_poll(signal)
    finally:
        calendar_service.remove_change_listener(signal.notify)
        signal.unbind()


async def _ensure_calendar_store(year):
    has_events = await asyncio.to_thread(calendar_service.store_has_events, year)
    if not has_events:
        logger.info("Track map calendar poll: no stored schedule for %s, creating it", year)
        await asyncio.to_thread(get_event_schedule, year, include_testing=True, force=True)
        return True
    return False


def _track_map_notice_for(event: dict, next_start) -> "TrackMapNotice | None":
    info = event_key_service.resolve_event(event["year"], event["event_name"])
    if info is None or info["cache_key"] is None:
        return None
    return TrackMapNotice(event["year"], event["event_name"], info["cache_key"], next_start)


async def _run_track_map_calendar_poll(signal):
    global _track_map_calendar_poll_failures

    while True:
        try:
            now = datetime.now(timezone.utc)
            signal.clear()
            found = await asyncio.to_thread(document_service._next_session, now.year, now)
            if found is None and await _ensure_calendar_store(now.year):
                signal.clear()
                found = await asyncio.to_thread(document_service._next_session, now.year, now)
            next_start = found[1] if found is not None else None

            decision = _calendar_poll_decision(
                now, next_start,
                _sched_num("trackMapDiscoveryDailyIntervalSeconds", 24 * 3600),
                _sched_num("trackMapDiscoveryHourlyIntervalSeconds", 3600))

            notice = None
            if decision.within_24h:
                notice = _track_map_notice_for(found[0], next_start)
            _track_map_notice.publish(notice)

            _track_map_calendar_poll_failures = 0
            await signal.sleep(decision.sleep_seconds)
        except asyncio.CancelledError:
            _track_map_notice.clear()
            logger.info("Track map calendar poll task stopped")
            break
        except Exception as e:
            _track_map_notice.clear()
            _track_map_calendar_poll_failures += 1
            logger.error(
                "Error in track map calendar poll task (%d consecutive failure(s)): %s",
                _track_map_calendar_poll_failures, e)
            await asyncio.sleep(_sched_num("pollErrorRecoverySeconds", 60))


async def track_map_fia_poll_task():
    global _track_map_fia_poll_failures

    await asyncio.sleep(_sched_num("serverReadyGraceSeconds", 5))

    while True:
        try:
            notice = _track_map_notice.snapshot()
            files_exist = notice is not None and _track_map_exists(
                event_key_service.event_path(CACHE_DIR, notice.year, notice.cache_key))
            wait = None
            if _fia_poll_should_attempt(notice, files_exist):
                logger.info(
                    "Track map FIA poll: %s %s has a session within 24h and no track map "
                    "yet -- polling FIA website", notice.year, notice.event_name)
                get_or_start_track_map_build(notice.year, notice.event_name, notice.cache_key)
                wait = _sched_num("trackMapDiscoveryHourlyIntervalSeconds", 3600)

            _track_map_fia_poll_failures = 0
            await _track_map_notice.wait_change(wait)
        except asyncio.CancelledError:
            logger.info("Track map FIA poll task stopped")
            break
        except Exception as e:
            _track_map_fia_poll_failures += 1
            logger.error(
                "Error in track map FIA poll task (%d consecutive failure(s)): %s",
                _track_map_fia_poll_failures, e)
            await asyncio.sleep(_sched_num("pollErrorRecoverySeconds", 60))


async def _run_track_map_build(year: int, event_name: str) -> str:
    """Run track map build."""
    record = await asyncio.to_thread(document_service.fetch_event_document, year, event_name)
    if record is None:
        logger.info(
            "Track map build: no Circuit Map document available yet "
            "for %s %s", year, event_name)
        return "no_document"

    await _notify_live(
        "F1 Live: circuit map found",
        f"Circuit map document for {event_name} found on FIA.com.",
        priority="default", tags="world_map,formula1")

    info = event_key_service.resolve_event(year, event_name)
    event_dir = (event_key_service.event_path(CACHE_DIR, year, info["cache_key"])
                 if info is not None and info["cache_key"] is not None else None)
    try:
        await _build_track_map_for_event(
            year, event_name, record["local_path"], record["track_map_page"])
    except Exception as e:
        await asyncio.to_thread(
            document_service.record_document, year, event_name, record, False,
            f"{type(e).__name__}: {e}", failure_kind="exception")
        if not getattr(e, "parse_reported", False):
            await _notify_live(
                "F1 Live: track map error",
                f"Track map generation failed for {event_name}: {type(e).__name__}: {e}",
                priority="high", tags="warning,formula1")
        raise

    built = event_dir is not None and _track_map_exists(event_dir)
    if event_dir is not None and built:
        await asyncio.to_thread(_record_track_source_url, event_dir, record.get("url"))
        await _notify_live(
            "F1 Live: track map ready",
            f"Track map and metadata generated for {event_name}.",
            priority="default", tags="white_check_mark,formula1")
    else:
        logger.error("Track map files were not written for %s %s", year, event_name)
        await _notify_live(
            "F1 Live: track map error",
            f"Track map files were not written for {event_name}.",
            priority="high", tags="warning,formula1")
    await asyncio.to_thread(
        document_service.record_document, year, event_name, record, built,
        None if built else "track map files were not written",
        failure_kind=None if built else "build_failed")
    return "built" if built else "build_failed"


async def _emit_track_map_ready(year: int, cache_key: str) -> None:
    """Emit track map ready."""
    svg_url = f"/api/v1/tracks/{year}/{cache_key}/map"
    meta_url = f"/api/v1/tracks/{year}/{cache_key}/metadata"
    try:
        await session_manager.broadcast_for_event(
            year, cache_key, {"topic": "trackGeometry", "data": {"url": svg_url}})
        await session_manager.broadcast_for_event(
            year, cache_key, {"topic": "trackMetadata", "data": {"url": meta_url}})
    except Exception as e:
        logger.warning("Track map ready broadcast failed for %s %s: %s", year, cache_key, e)


async def _emit_track_map_build_state(year: int, cache_key: str, state: str) -> None:
    try:
        await session_manager.broadcast_for_event(
            year, cache_key, {"topic": "trackMapBuild", "data": {"state": state}})
    except Exception as e:
        logger.warning("Track map build state broadcast failed for %s %s: %s", year, cache_key, e)


def track_map_build_running(year: int, cache_key: str) -> bool:
    task = _track_map_builds.get(f"{year}|{cache_key}")
    return task is not None and not task.done()


def _track_map_build_timeout_s() -> float:
    val = settings.get("trackMap.buildTimeoutSeconds", 300.0)
    try:
        return float(val) if val is not None else 300.0
    except (TypeError, ValueError):
        return 300.0


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def _record_track_map_attempt(year: int, event_name: str, started_utc: str, outcome: str,
                                    failure: str | None = None, new_attempt: bool = True) -> None:
    try:
        await asyncio.to_thread(
            document_service.record_track_map_attempt, year, event_name,
            started_utc=started_utc, finished_utc=_utc_now_iso(), outcome=outcome,
            failure=failure, new_attempt=new_attempt)
    except Exception as e:
        logger.error("Track map catalog update failed for %s %s: %s", year, event_name, e)


async def _settle_track_map_build(year: int, event_name: str, task_key: str,
                                  inner: asyncio.Task, started_utc: str,
                                  new_attempt: bool) -> str:
    try:
        outcome = inner.result()
    except Exception as e:
        logger.error("Track map build failed for %s %s (%s): %s", year, event_name, task_key, e)
        _track_map_build_errors[task_key] = str(e)
        _track_map_build_failed_at[task_key] = datetime.now(timezone.utc)
        await _record_track_map_attempt(
            year, event_name, started_utc, "exception", f"{type(e).__name__}: {e}", new_attempt)
        return "build_failed"
    _track_map_build_errors.pop(task_key, None)
    _track_map_build_failed_at.pop(task_key, None)
    await _record_track_map_attempt(year, event_name, started_utc, outcome, None, new_attempt)
    return outcome


async def _finish_late_track_map_build(year: int, event_name: str, cache_key: str,
                                       task_key: str, inner: asyncio.Task,
                                       started_utc: str) -> str:
    try:
        await asyncio.wait({inner})
    except asyncio.CancelledError:
        inner.cancel()
        raise
    outcome = await _settle_track_map_build(
        year, event_name, task_key, inner, started_utc, new_attempt=False)
    logger.info("Track map build for %s %s finished after the bound: %s",
                year, event_name, outcome)
    if outcome == "built":
        await _emit_track_map_build_state(year, cache_key, "idle")
        await _emit_track_map_ready(year, cache_key)
    return outcome


def get_or_start_track_map_build(year: int, event_name: str, cache_key: str) -> asyncio.Task:
    task_key = f"{year}|{cache_key}"
    existing = _track_map_builds.get(task_key)
    if existing and not existing.done():
        return existing
    late = _track_map_late_builds.get(task_key)
    if late is not None and not late.done():
        return late

    async def _run() -> str:
        cleared = False
        inner = None

        def release() -> None:
            if _track_map_builds.get(task_key) is asyncio.current_task():
                _track_map_builds.pop(task_key, None)

        try:
            await _emit_track_map_build_state(year, cache_key, "building")
            started_utc = _utc_now_iso()
            bound_s = _track_map_build_timeout_s()
            inner = asyncio.create_task(_run_track_map_build(year, event_name))
            done, _ = await asyncio.wait({inner}, timeout=bound_s)
            if inner in done:
                outcome = await _settle_track_map_build(
                    year, event_name, task_key, inner, started_utc, new_attempt=True)
            else:
                outcome = "timeout"
                reason = f"timed out after {bound_s:g} s"
                logger.warning("Track map build for %s %s (%s) %s; no map available",
                               year, event_name, task_key, reason)
                _track_map_build_errors[task_key] = reason
                _track_map_build_failed_at[task_key] = datetime.now(timezone.utc)
                await _record_track_map_attempt(year, event_name, started_utc, "timeout", reason)
                parse_alerts.report("timeout", reason, event=f"{year} {event_name}",
                                    document="circuit map", log=logger)
                await _notify_live(
                    "F1 Live: track map error",
                    f"Track map generation for {event_name} {reason}.",
                    priority="high", tags="warning,formula1")
                late = asyncio.create_task(_finish_late_track_map_build(
                    year, event_name, cache_key, task_key, inner, started_utc))
                _track_map_late_builds[task_key] = late
                late.add_done_callback(
                    lambda t: _track_map_late_builds.pop(task_key, None)
                    if _track_map_late_builds.get(task_key) is t else None)
            inner = None
            release()
            await _emit_track_map_build_state(
                year, cache_key, "failed" if outcome in ("build_failed", "timeout") else "idle")
            cleared = True
        finally:
            if inner is not None:
                inner.cancel()
            release()
            if not cleared:
                await _emit_track_map_build_state(year, cache_key, "idle")
        if outcome == "built":
            await _emit_track_map_ready(year, cache_key)
        return outcome

    task = asyncio.create_task(_run())
    _track_map_builds[task_key] = task
    return task


def track_map_client_state(year: int, cache_key: str, event_name: str | None) -> str:
    if track_map_build_running(year, cache_key):
        return "building"
    if event_name is None or _track_map_exists(event_key_service.event_path(CACHE_DIR, year, cache_key)):
        return "idle"
    try:
        entry = document_service.catalog_entry(year, event_name)
    except Exception as e:
        logger.error("Track map catalog read failed for %s %s: %s", year, event_name, e)
        return "idle"
    return "failed" if entry is not None and entry.get("track_map") == "failed" else "idle"


TRACK_MAP_ON_DEMAND_COOLDOWN = timedelta(hours=1)
_track_map_on_demand_attempted: dict = {}


def _persisted_failure_within_cooldown(year: int, event_name: str, now: datetime) -> bool:
    try:
        entry = document_service.catalog_entry(year, event_name)
    except Exception as e:
        logger.error("Track map catalog read failed for %s %s: %s", year, event_name, e)
        return False
    if entry is None or entry.get("track_map") != "failed":
        return False
    try:
        finished = datetime.fromisoformat(entry.get("track_map_attempt_finished_utc") or "")
    except (ValueError, TypeError):
        return False
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=timezone.utc)
    return timedelta(0) <= (now - finished) < TRACK_MAP_ON_DEMAND_COOLDOWN


def request_track_map_build_on_session_open(year: int, event_name: str, cache_key: str) -> None:
    if settings.fed_by_ds():
        return
    task_key = f"{year}|{cache_key}"
    now = datetime.now(timezone.utc)
    last_attempt = _track_map_on_demand_attempted.get(task_key)
    if ((last_attempt is not None and (now - last_attempt) < TRACK_MAP_ON_DEMAND_COOLDOWN)
            or _persisted_failure_within_cooldown(year, event_name, now)):
        logger.info(
            "Track map on-demand build skipped for %s %s: attempted within the last hour",
            year, event_name)
        return
    _track_map_on_demand_attempted[task_key] = now
    get_or_start_track_map_build(year, event_name, cache_key)


async def _ensure_track_map_on_demand(year: int, event_name: str, cache_key: str) -> None:
    """Ensure track map on demand."""
    event_dir = event_key_service.event_path(CACHE_DIR, year, cache_key)
    if _track_map_exists(event_dir):
        await _emit_track_map_ready(year, cache_key)
        return
    request_track_map_build_on_session_open(year, event_name, cache_key)


_schedule_self_heal_failures = 0
SELF_HEAL_OUTSIDE_24H_SECONDS = 24 * 3600


def _self_heal_interval(now, next_start, hourly: float) -> float:
    if next_start is None:
        return hourly
    until = next_start - now
    if until <= document_service.TWENTY_FOUR_HOURS:
        return hourly
    to_zone = (until - document_service.TWENTY_FOUR_HOURS).total_seconds()
    return max(hourly, min(SELF_HEAL_OUTSIDE_24H_SECONDS, to_zone))


async def _self_heal_sleep(hourly: float, year: int) -> float:
    now = datetime.now(timezone.utc)
    try:
        found = await asyncio.to_thread(document_service._next_session, year, now)
    except Exception:
        return hourly
    return _self_heal_interval(now, found[1] if found is not None else None, hourly)


async def schedule_self_heal():
    global _schedule_self_heal_failures

    await asyncio.sleep(_sched_num("serverReadyGraceSeconds", 5))

    while True:
        try:
            interval = _sched_num("scheduleSelfHealIntervalSeconds", 60 * 60)
            current_year = datetime.now(timezone.utc).year
            schedule = await asyncio.to_thread(
                get_event_schedule, current_year, include_testing=True, force=True
            )
            if schedule is not None and len(schedule) > 0:
                _schedule_self_heal_failures = 0
                logger.debug(
                    "Schedule self-heal refresh OK for %s (%d events)",
                    current_year, len(schedule),
                )
            else:
                _schedule_self_heal_failures += 1
                logger.warning(
                    "Schedule self-heal refresh for %s returned empty/degraded "
                    "(%d consecutive failure(s))",
                    current_year, _schedule_self_heal_failures,
                )
            await asyncio.sleep(await _self_heal_sleep(interval, current_year))
        except asyncio.CancelledError:
            logger.info("Schedule self-heal task stopped")
            break
        except Exception as e:
            _schedule_self_heal_failures += 1
            logger.error(
                "Error in schedule self-heal refresh (%d consecutive failure(s)): %s",
                _schedule_self_heal_failures, e,
            )
            await asyncio.sleep(_sched_num("pollErrorRecoverySeconds", 60))


_TMP_SWEEP_MIN_AGE_S = {
    "db": 6 * 3600,
    "trackmap_build_": 3600,
    "fia_doc_": 24 * 3600,
}
TMP_SWEEP_INTERVAL_SECONDS = 24 * 3600


def _active_session_db_paths() -> set:
    from app.processing.session import session_manager
    return {
        engine._db._db_path for engine in session_manager._engines.values()
        if engine._db is not None
    }


def _sweep_tmp_dir(startup: bool) -> int:
    """Sweep tmp dir."""
    from app.config import REPLAY_DEBUG, TMP_DIR
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    swept = 0
    if startup:
        for path in list(TMP_DIR.iterdir()):
            if REPLAY_DEBUG and not path.name.startswith(("trackmap_build_", "fia_doc_")):
                continue
            try:
                if path.is_dir():
                    shutil.rmtree(path)
                else:
                    path.unlink()
                swept += 1
            except OSError:
                pass
        return swept

    now = time.time()
    active_dbs = _active_session_db_paths()
    for path in list(TMP_DIR.iterdir()):
        name = path.name
        if name.endswith((".db", ".db-wal", ".db-shm")):
            if REPLAY_DEBUG:
                continue
            db_path = TMP_DIR / (name.split(".db", 1)[0] + ".db")
            if db_path in active_dbs:
                continue
            min_age = _TMP_SWEEP_MIN_AGE_S["db"]
        elif name.startswith("trackmap_build_"):
            min_age = _TMP_SWEEP_MIN_AGE_S["trackmap_build_"]
        elif name.startswith("fia_doc_"):
            min_age = _TMP_SWEEP_MIN_AGE_S["fia_doc_"]
        else:
            continue

        try:
            age = now - path.stat().st_mtime
        except OSError:
            continue
        if age < min_age:
            continue
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            swept += 1
        except OSError:
            pass
    return swept


async def tmp_sweep_task():
    """Tmp sweep task."""
    while True:
        await asyncio.sleep(TMP_SWEEP_INTERVAL_SECONDS)
        try:
            swept = await asyncio.to_thread(_sweep_tmp_dir, False)
            if swept:
                logger.info("Daily tmp sweep: cleared %d stale item(s) from TMP_DIR", swept)
        except Exception:
            logger.exception("Daily tmp sweep failed")


@asynccontextmanager
async def lifespan(app: FastAPI):
    kill_orphan_ffmpeg()

    _swept = await asyncio.to_thread(_sweep_tmp_dir, True)
    if _swept:
        logger.info("Startup sweep: cleared %d orphan item(s) from TMP_DIR", _swept)

    try:
        await asyncio.to_thread(event_key_service.sync_registers_at_startup)
    except Exception:
        logger.exception("Startup register sync failed")

    live_monitor_task = asyncio.create_task(live_session_monitor())
    logger.info("Started live session monitor")

    session_poll_task = asyncio.create_task(session_poll_loop())
    logger.info("Started ArchiveStatus session poll loop")

    schedule_self_heal_task = asyncio.create_task(schedule_self_heal())
    logger.info("Started schedule self-heal task")

    track_map_handles: tuple[asyncio.Task, ...] = ()
    if settings.fed_by_ds():
        logger.info("ds.url is set: track data comes from the DS, no track map polling")
    else:
        track_map_handles = (asyncio.create_task(track_map_calendar_poll_task()),
                             asyncio.create_task(track_map_fia_poll_task()))
        logger.info("Started track map calendar and FIA poll tasks")

    tmp_sweep_task_handle = asyncio.create_task(tmp_sweep_task())
    logger.info("Started daily tmp sweep task")

    yield

    live_monitor_task.cancel()
    try:
        await live_monitor_task
    except asyncio.CancelledError:
        pass

    session_poll_task.cancel()
    try:
        await session_poll_task
    except asyncio.CancelledError:
        pass

    schedule_self_heal_task.cancel()
    try:
        await schedule_self_heal_task
    except asyncio.CancelledError:
        pass

    for handle in track_map_handles:
        handle.cancel()
    await asyncio.gather(*track_map_handles, return_exceptions=True)

    _track_map_notice.clear()

    tmp_sweep_task_handle.cancel()
    try:
        await tmp_sweep_task_handle
    except asyncio.CancelledError:
        pass

    if _active_live_capture["session_id"]:
        try:
            await live_capture.stop(_active_live_capture["session_id"])
        except Exception:
            pass

    for cap in (radar_capture, forecast_capture):
        try:
            cap.stop()
        except Exception:
            pass
    try:
        from app.services.livetiming_fetcher import livetiming_fetcher
        await livetiming_fetcher.close()
    except Exception:
        pass


app = FastAPI(
    title="Formula 1 Live Timing API",
    description="API for F1 Live Timing data replay and streaming",
    version=get_version(),
    lifespan=lifespan,
)

class _AllowlistCORSMiddleware(CORSMiddleware):
    def is_allowed_origin(self, origin: str) -> bool:
        return settings.origin_allowed(origin)


_HOST_REFUSED_BODY = (
    "Invalid host header. This host is not allowed: add the name or address you "
    "browse to to F1UNLEASHED_ALLOWED_HOSTS (environment or instance.env) and restart."
)
_ORIGIN_REFUSED_BODY = "Origin not allowed."
_REFUSED_HOSTS_CAP = 32
_REFUSED_HOST_LOG_LEN = 100
_refused_hosts: set = set()
_refused_origins: set = set()


def _log_refused_host(host) -> None:
    shown = "".join(c if c.isprintable() else "?" for c in (host or ""))[:_REFUSED_HOST_LOG_LEN]
    if shown in _refused_hosts or len(_refused_hosts) >= _REFUSED_HOSTS_CAP:
        return
    _refused_hosts.add(shown)
    logger.warning(
        "Refused request with Host %r: add it to F1UNLEASHED_ALLOWED_HOSTS "
        "(environment or instance.env) and restart", shown)


def _log_refused_origin(origin) -> None:
    shown = "".join(c if c.isprintable() else "?" for c in origin)[:_REFUSED_HOST_LOG_LEN]
    if shown in _refused_origins or len(_refused_origins) >= _REFUSED_HOSTS_CAP:
        return
    _refused_origins.add(shown)
    logger.warning(
        "Refused request with Origin %r: only allowed hosts may open "
        "websockets or change state", shown)


_ORIGIN_EXEMPT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class _HostGuardMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        host = None
        origins = []
        for name, value in scope.get("headers", []):
            if name == b"host" and host is None:
                host = value.decode("latin-1")
            elif name == b"origin":
                origins.append(value.decode("latin-1"))
        if settings.host_allowed(host):
            guarded = scope["type"] == "websocket" \
                or scope["method"] not in _ORIGIN_EXEMPT_METHODS
            if guarded and origins \
                    and (len(origins) > 1 or not settings.origin_allowed(origins[0])):
                _log_refused_origin(", ".join(origins))
                if scope["type"] == "http" or "websocket.http.response" in scope.get("extensions", {}):
                    await PlainTextResponse(_ORIGIN_REFUSED_BODY, status_code=403)(
                        scope, receive, send)
                else:
                    await send({"type": "websocket.close", "code": 1008})
                return
            await self.app(scope, receive, send)
            return
        _log_refused_host(host)
        if scope["type"] == "http" or "websocket.http.response" in scope.get("extensions", {}):
            await PlainTextResponse(_HOST_REFUSED_BODY, status_code=400)(scope, receive, send)
        else:
            await send({"type": "websocket.close", "code": 1008})


app.add_middleware(
    _AllowlistCORSMiddleware,
    allow_origins=[],
    allow_methods=["GET"],
    allow_headers=["*"],
    allow_credentials=False,
)
app.add_middleware(_HostGuardMiddleware)

app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")


def _asset(path: str) -> str:
    """Asset."""
    try:
        mtime = int((Path("static") / path).stat().st_mtime)
        return f"/static/{path}?v={mtime}"
    except OSError:
        return f"/static/{path}"


templates.env.globals["asset"] = _asset
templates.env.globals["client_log_level"] = client_log_level()

app.include_router(auth.router, prefix="/api/v1/auth", tags=["auth"])
app.include_router(races.router, prefix="/api/v1", tags=["races"])
app.include_router(livetiming.router, prefix="/api/v1", tags=["livetiming"])
app.include_router(livetiming_stream.router, prefix="/api/v1", tags=["livetiming-stream"])
app.include_router(process_router.router, prefix="/api/v1", tags=["livetiming-process"])
app.include_router(weather.router, prefix="/api/v1", tags=["weather"])
app.include_router(settings_router.router, prefix="/api/v1", tags=["settings"])
app.include_router(telemetry_router.router, prefix="/api/v1", tags=["telemetry"])
app.include_router(tracks.router, prefix="/api/v1", tags=["tracks"])
app.include_router(metrics_router.router, prefix="/api/v1", tags=["metrics"])


@app.get("/")
def root(request: Request):
    return templates.TemplateResponse(request, "index.html")


GUIDE_PARTS = [
    ("main", "Main window"),
    ("practice", "Practice"),
    ("qualifying", "Qualifying"),
    ("race", "Race"),
    ("support", "Support"),
]


@app.get("/help")
@app.get("/help/{part}")
def help_page(request: Request, part: str = "main"):
    """Help page."""
    import markdown as _md
    valid = {k for k, _ in GUIDE_PARTS}
    if part not in valid:
        part = "main"
    try:
        text = Path(f"docs/guide/{part}.md").read_text(encoding="utf-8")
        content = _md.markdown(
            text, extensions=["tables", "fenced_code", "toc", "sane_lists"])
    except OSError:
        content = "<p>Documentation not found.</p>"
    nav = [(k, label, k == part) for k, label in GUIDE_PARTS]
    return templates.TemplateResponse(
        request, "help.html", {"content": content, "nav": nav})


@app.get("/api/v1/version")
def version_info():
    """Version info."""
    return check_latest_release()


@app.get("/browser")
def browser():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/", status_code=301)


def _session_page(request: Request, year: int | None, event: str | None,
                  session: str | None, session_type: str):
    """Session page."""
    session_id = None
    if year is not None and event and session:
        session_id = event_key_service.session_id(year, event, session)
    return templates.TemplateResponse(
        request,
        "pages/session.html",
        {
            "session_id": session_id,
            "session_type": session_type,
        },
    )


@app.get("/qualifying")
def qualifying_page(request: Request, year: int = None, event: str = None, session: str = None):
    return _session_page(request, year, event, session, "qualifying")


@app.get("/practice")
def practice_page(request: Request, year: int = None, event: str = None, session: str = None):
    return _session_page(request, year, event, session, "practice")


@app.get("/race")
def race_page(request: Request, year: int = None, event: str = None, session: str = None):
    return _session_page(request, year, event, session, "race")


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.get("/api/v1/live-capture/status")
def get_live_capture_status():
    """Get live capture status."""
    if _active_live_capture["session_id"]:
        try:
            info = live_capture.get_status(_active_live_capture["session_id"])
            return {
                "active": True,
                "event_name": _active_live_capture["event_name"],
                "session_type": _active_live_capture["session_type"],
                "session_id": _active_live_capture["session_id"],
                "status": info.get("status"),
                "message_count": info.get("message_count", 0),
            }
        except Exception:
            pass

    return {
        "active": False,
        "event_name": None,
        "session_type": None,
        "session_id": None,
    }


@app.get("/favicon.ico")
def favicon():
    return FileResponse("static/favicon.svg", media_type="image/svg+xml")
