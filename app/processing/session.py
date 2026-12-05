"""Session."""

import asyncio
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from typing import Any, Optional

from fastapi import WebSocket

from app import analysis
from app.config import REPLAY_DEBUG, CACHE_DIR
from app.log_levels import VERBOSE
from app.processing.clock import PlaybackClock, ClockState
from app.processing.database import SessionDatabase
from app.processing.file_reader import load_session_info_from_live_jsonl, parse_scheduled_start_utc, _parse_timestamp
from app.processing.preprocessor import SessionPreProcessor, run_end_of_session_analysis
from app.processing.weather_ingest import WEATHER_TOPICS
from app.processing import analysis_store, topics
from app import settings as settings_store
from app.services.live_capture import live_capture
from app.services import event_key_service, telemetry
from app.utils import comm_log

logger = logging.getLogger(__name__)

_WEATHER_MARKS = ",".join("?" * len(WEATHER_TOPICS))


def _is_number(v: Any) -> bool:
    """Is number."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _log_task_exception(task: "asyncio.Task") -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("background task failed", exc_info=exc)


TICK_INTERVAL = 0.016

CLOCK_HEARTBEAT_INTERVAL_S = 0.25

AUDIO_EDGE_STALE_S = 9.0
AUDIO_EDGE_STEP_SLACK_S = 0.2
AUDIO_EDGE_MIN_UNIT_S = 1.0
DATA_EDGE_STALE_S = 30.0
LIVE_EDGE_SEEK_TOLERANCE_MS = 2000

_DEBUG = REPLAY_DEBUG


def _read_tail_lines(path: Path) -> list[str]:
    """Read tail lines."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 4096))
            tail = f.read().decode("utf-8", "ignore")
    except OSError:
        return []
    return [ln for ln in tail.splitlines() if ln.strip()]


def _edge_growth_advance(edges_s: list[float], age_s: float) -> float:
    """Edge growth advance."""
    growths = [b - a for a, b in zip(edges_s, edges_s[1:])]
    if not growths or growths[-1] < AUDIO_EDGE_MIN_UNIT_S:
        return 0.0
    unit = min(g for g in growths if g >= AUDIO_EDGE_MIN_UNIT_S)
    return unit if age_s - AUDIO_EDGE_STEP_SLACK_S >= unit else 0.0


def _last_segment_complete(segs: list) -> bool:
    return bool(segs) and bool(segs[-1].get("start_utc")) and (segs[-1].get("duration") or 0) > 0


class SessionEngine:
    def __init__(self, session_path: Path, session_name: str, session_type: str = "",
                 live: bool = False):
        self._session_path = session_path
        self._session_name = session_name
        self._session_type = session_type
        self._live = live

        self._clock: Optional[PlaybackClock] = None
        self._db: Optional[SessionDatabase] = None
        self._preprocessor: Optional[SessionPreProcessor] = None

        self._session_info: dict[str, Any] = {}
        self._audio_info: Optional[dict[str, Any]] = None
        self._start_time: Optional[datetime] = None
        self._duration: float = 0.0

        self._last_offset_ms = 0
        self._last_live_rowid = 0
        self._last_ev_count = -1
        self._last_pushed_dur = -1.0
        self._cached_data_edge_ms: Optional[int] = None
        self._last_clock_broadcast_mono: Optional[float] = None
        self._ended = False
        self._terminal = False
        self._data_live = True
        self._preprocess_done = asyncio.Event()
        self._preprocess_error: Optional[str] = None
        self._bg_tasks: set = set()
        self._baseline_ready = asyncio.Event()

        self._clients: dict[int, WebSocket] = {}
        self._client_counter = 0
        self._ever_had_client = False

        self._preprocess_task: Optional[asyncio.Task] = None
        self._analysis_task: Optional[asyncio.Task] = None
        self._playback_task: Optional[asyncio.Task] = None
        self._duration_task: Optional[asyncio.Task] = None
        self._rates_task: Optional[asyncio.Task] = None
        self._running = False
        self._pending_play = False
        self._initial_live_seek_done = False
        self._awaiting_clock: set[int] = set()

        self._capture_attached = False
        self._live_ref_mono: Optional[float] = None
        self._late_tail = False
        self._ref_generation = 0
        self._ref_arm_rowid: Optional[int] = None

    @property
    def session_name(self) -> str:
        return self._session_name

    @property
    def clock(self) -> Optional[PlaybackClock]:
        return self._clock

    async def start(self) -> None:
        logger.info(f"Starting session engine for {self._session_name}")

        self._session_info = load_session_info_from_live_jsonl(self._session_path)

        await self._load_audio_info()

        if not self._session_type:
            si_type = (self._session_info.get("Type") or "").lower()
            si_name = (self._session_info.get("Name") or "").lower()
            if "qualifying" in si_type or "qualifying" in si_name or "shootout" in si_type:
                self._session_type = "qualifying"
            elif si_type in ("race", "sprint"):
                self._session_type = "race"
            else:
                self._session_type = "practice"

        self._db = SessionDatabase(self._session_path)
        capturing = live_capture.is_capturing_path(self._session_path)
        self._capture_attached = capturing
        if capturing and not self._live:
            self._live = True
        reuse = False
        if not capturing:
            base = self._db._db_path
            if base.exists():
                try:
                    import sqlite3
                    from app.processing.preprocessor import processor_code_version
                    from app.processing.processors.delta_model_processor import timing_fingerprint
                    c = sqlite3.connect(f"file:{base}?mode=ro", uri=True)
                    status = c.execute(
                        "SELECT value FROM processing_meta WHERE key='status'").fetchone()
                    ver = c.execute(
                        "SELECT value FROM processing_meta WHERE key='processor_version'").fetchone()
                    fp = c.execute(
                        "SELECT value FROM processing_meta WHERE key='timing_fingerprint'").fetchone()
                    rejected = c.execute(
                        "SELECT value FROM processing_meta WHERE key='publisher_key_rejected'").fetchone()
                    c.close()
                    reuse = bool(status and status[0] == "complete"
                                 and not (rejected and rejected[0] == "1")
                                 and ver and ver[0] == processor_code_version()
                                 and fp and fp[0] == timing_fingerprint(self._session_path, self._session_type))
                except Exception:
                    reuse = False
            if not reuse:
                for suffix in ("", "-wal", "-shm"):
                    base.with_name(base.name + suffix).unlink(missing_ok=True)
        self._db.open()

        self._running = True

        if capturing or reuse:
            self._preprocess_done.set()
            self._baseline_ready.set()
            if reuse:
                _edge_ms = self._data_edge_ms()
                if _edge_ms:
                    self._duration = _edge_ms / 1000.0
                if analysis.runs_here() and (
                        analysis_store.load(self._session_path, "pecking_order") is None
                        or not self._position_timing_current()):
                    self._analysis_task = self._spawn_bg(run_end_of_session_analysis(self._session_path))
            logger.info(
                f"{'Reusing complete transient DB' if reuse else 'Session DB built live by capture'}"
                f": {self._session_name}")
        else:
            logger.info(f"Building transient DB for {self._session_name}")
            self._preprocessor = SessionPreProcessor(
                self._session_path, self._session_type,
                scheduled_start_utc=parse_scheduled_start_utc(self._session_info),
            )
            self._preprocess_task = asyncio.create_task(
                self._run_preprocess()
            )
            self._duration = 0.0

        self._ensure_clock()

        if self._live or not self._preprocess_done.is_set():
            self._duration_task = asyncio.create_task(self._track_duration())

        if self._live:
            self._rates_task = asyncio.create_task(self._live_rates_loop())

    def _ensure_clock(self) -> None:
        """Ensure clock."""
        if self._clock is not None or not self._db:
            return
        start_iso = self._db.get_meta("start_time")
        if not start_iso:
            return
        try:
            start = datetime.fromisoformat(start_iso)
        except ValueError:
            return
        self._start_time = start
        self._clock = PlaybackClock(start)
        if getattr(self, "_pending_play", False):
            self._pending_play = False
            self._spawn_bg(self._play())
        if getattr(self, "_awaiting_clock", None):
            self._spawn_bg(self._announce_clock())

    async def _announce_clock(self) -> None:
        """Announce clock."""
        waiting = [self._clients[cid] for cid in sorted(self._awaiting_clock) if cid in self._clients]
        self._awaiting_clock.clear()
        if not waiting:
            return
        self._initial_live_seek()
        events = self._scrubber_events()
        audio_info = await asyncio.to_thread(self._build_audio_info_for_client)
        for ws in waiting:
            await self._send_to_client(ws, {
                "topic": "state:full",
                "data": self._state_full_payload(events, audio_info),
            })
            await self._send_restore(ws)

    async def _run_preprocess(self) -> None:
        try:
            await self._preprocessor.run(
                tail_follow=False,
                on_baseline_ready=self._baseline_ready.set,
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception(f"Pre-processing failed for {self._session_name}")
            self._preprocess_error = str(e) or "pre-processing failed"
        finally:
            if self._preprocessor.failed and not self._preprocess_error:
                self._preprocess_error = "pre-processing failed"
            self._preprocessor.close()
            _edge_ms = self._data_edge_ms()
            if _edge_ms:
                self._duration = _edge_ms / 1000.0
            self._preprocess_done.set()
            self._baseline_ready.set()
            if self._preprocess_error:
                self._spawn_bg(self._broadcast({
                    "topic": "error",
                    "data": {"message": f"Session build failed: {self._preprocess_error}"},
                }))

    def _spawn_bg(self, coro) -> asyncio.Task:
        t = asyncio.create_task(coro)
        self._bg_tasks.add(t)
        t.add_done_callback(self._bg_tasks.discard)
        t.add_done_callback(_log_task_exception)
        return t

    def _position_timing_current(self) -> bool:
        from app.analysis import position_timing
        return position_timing.has_current_version(self._session_path)

    async def _finish_position_timing(self) -> None:
        if not analysis.runs_here() or not self._preprocess_done.is_set() or self._preprocess_error:
            return
        if self._preprocess_task is not None and self._preprocess_task.cancelled():
            return
        try:
            task = self._analysis_task
            if task is not None and not task.done():
                await asyncio.wait({task})
            elif not self._position_timing_current():
                from app.analysis import position_timing
                await asyncio.to_thread(position_timing.compute_and_save, self._session_path)
        except Exception:
            logger.exception(f"Position-timing analysis before cleanup failed: {self._session_name}")

    async def stop(self) -> None:
        self._running = False

        if self._playback_task and not self._playback_task.done():
            self._playback_task.cancel()
            try:
                await self._playback_task
            except asyncio.CancelledError:
                pass

        if self._duration_task and not self._duration_task.done():
            self._duration_task.cancel()
            try:
                await self._duration_task
            except asyncio.CancelledError:
                pass

        if self._rates_task and not self._rates_task.done():
            self._rates_task.cancel()
            try:
                await self._rates_task
            except asyncio.CancelledError:
                pass

        if self._preprocess_task and not self._preprocess_task.done():
            if self._preprocessor:
                await self._preprocessor.stop()
            self._preprocess_task.cancel()
            try:
                await self._preprocess_task
            except asyncio.CancelledError:
                pass

        if self._db:
            db_path = self._db._db_path
            clear = not _DEBUG and not live_capture.is_capturing_path(self._session_path)
            if clear:
                await self._finish_position_timing()
            self._db.close()
            if clear:
                for suffix in ("", "-wal", "-shm"):
                    db_path.with_name(db_path.name + suffix).unlink(missing_ok=True)

        for ws in list(self._clients.values()):
            try:
                await ws.close()
            except Exception:
                pass
        self._clients.clear()

        logger.info(f"Session engine stopped for {self._session_name}")

    async def _load_audio_info(self) -> None:
        audio_info_file = self._session_path / "audio_info.json"
        rotated_info = sorted(self._session_path.glob("audio_info.[0-9][0-9][0-9].json"))
        if rotated_info:
            audio_info_file = rotated_info[0]
        if not audio_info_file.exists():
            return
        with open(audio_info_file, "r", encoding="utf-8") as f:
            self._audio_info = json.load(f)
        self._audio_info["segments"] = await asyncio.to_thread(self._build_audio_segments)

    def _session_year_cache_key(self) -> tuple:
        """Session year cache key."""
        try:
            year_part = self._session_path.parent.parent.name
            if not year_part.isdigit():
                return None, None
            return int(year_part), self._session_path.parent.name
        except (AttributeError, IndexError):
            return None, None

    def _state_full_payload(self, events: list, audio_info) -> dict:
        """State full payload."""
        year, cache_key = self._session_year_cache_key()
        return {
            "sessionType": self._session_type,
            "year": year,
            "cacheKey": cache_key,
            "isLive": self._live,
            "audioInfo": audio_info,
            "startTime": self._start_time.isoformat() if self._start_time else None,
            "endTime": (self._start_time + timedelta(seconds=self._duration)).isoformat()
                       if self._start_time else None,
            "duration": self._duration,
            "isPlaying": self._clock.state == ClockState.PLAYING if self._clock else False,
            "speed": self._clock.speed if self._clock else 1.0,
            "offset": self._clock.offset_seconds if self._clock else 0.0,
            "finished": self._terminal,
            "dataEdge": (self._data_edge_ms() or 0) / 1000.0,
            "audioEdge": self._audio_end_offset(),
            "scanProgress": 100.0 if self._preprocess_done.is_set() else 0.0,
            "preprocessError": self._preprocess_error,
            "cacheBytes": self._cache_bytes(),
            "events": events,
        }

    async def add_client(self, ws: WebSocket, start_at_zero: bool = False) -> int:
        """Add client."""
        self._client_counter += 1
        client_id = self._client_counter
        self._clients[client_id] = ws
        self._ever_had_client = True

        if start_at_zero and self._clock is not None and self._clock.offset_seconds > 0:
            logger.info("Client requested start-from-zero — rewinding playhead")
            await self._seek(0.0)

        if self._live and self._audio_info is None:
            await self._load_audio_info()

        self._ensure_clock()
        had_clock = self._clock is not None

        if self._live and self._db:
            edge_ms = self._live_edge_ms()
            if edge_ms:
                new_dur = edge_ms / 1000.0
                if new_dur > self._duration:
                    self._duration = new_dur

        events = self._scrubber_events()

        audio_info = await asyncio.to_thread(self._build_audio_info_for_client)
        await self._send_to_client(ws, {
            "topic": "state:full",
            "data": self._state_full_payload(events, audio_info),
        })

        if self._preprocess_error:
            await self._send_to_client(ws, {
                "topic": "error",
                "data": {"message": f"Session build failed: {self._preprocess_error}"},
            })

        self._initial_live_seek()

        try:
            await asyncio.wait_for(self._baseline_ready.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            logger.warning(
                f"{self._session_name}: baseline not ready after 30s; "
                f"restoring anyway")

        self._ensure_clock()
        if self._clock is None:
            self._awaiting_clock.add(client_id)
        elif not had_clock:
            await self._send_to_client(ws, {
                "topic": "state:full",
                "data": self._state_full_payload(events, audio_info),
            })

        if self._clock and self._db:
            if not self._live and not self._preprocess_done.is_set() and not self._last_live_rowid:
                self._last_live_rowid = self._db.get_max_rowid()
            await self._send_restore(ws)

        if self._session_path in publisher_key_rejected:
            await self._send_to_client(ws, KEY_REJECTED_MESSAGE)

        logger.info(f"Client {client_id} connected to {self._session_name} ({len(self._clients)} total)")
        return client_id

    def _scrubber_events(self) -> list:
        if not self._db:
            return []
        rows = self._db._conn.execute(
            "SELECT offset_ms, topic, data FROM messages WHERE topic = 'event' ORDER BY offset_ms"
        ).fetchall()
        return [{"offset_ms": r[0], "topic": r[1], "data": json.loads(r[2])} for r in rows]

    def _initial_live_seek(self) -> None:
        if self._live and self._clock and self._db and not self._initial_live_seek_done:
            edge_ms = self._live_edge_ms()
            if edge_ms:
                self._duration = edge_ms / 1000.0
                self._clock.seek_to_offset(self._duration)
                self._last_offset_ms = int(self._duration * 1000)
                self._last_live_rowid = self._db.get_max_rowid()
            self._initial_live_seek_done = True

    async def _send_restore(self, ws) -> None:
        offset_ms = int(self._clock.offset_seconds * 1000)
        state = self._db.get_state_at(offset_ms)
        if logger.isEnabledFor(VERBOSE):
            logger.log(VERBOSE, "Restore for %s: %d state rows at offset %d ms",
                       self._session_name, len(state), offset_ms)
        if state:
            restore_messages = []
            for topic, entry in state.items():
                restore_messages.append({
                    "topic": topic,
                    "data": entry["data"],
                    "offset_ms": entry["offset_ms"],
                })
            await self._send_to_client(ws, {
                "topic": "state:restore",
                "data": restore_messages,
                "offset_ms": offset_ms,
            })

        await self._send_restore_extras(offset_ms, ws)

    def remove_client(self, client_id: int) -> None:
        self._clients.pop(client_id, None)
        self._awaiting_clock.discard(client_id)
        logger.info(f"Client {client_id} disconnected from {self._session_name} ({len(self._clients)} total)")

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def handle_command(self, cmd: dict[str, Any]) -> None:
        if not isinstance(cmd, dict):
            logger.warning(f"Ignoring non-object command: {cmd!r}")
            return
        action = cmd.get("cmd", "")

        if action == "play":
            await self._play()
        elif action == "pause":
            await self._pause()
        elif action == "seek":
            offset = cmd.get("offset", 0.0)
            if not _is_number(offset):
                logger.warning(f"Ignoring seek with non-numeric offset: {offset!r}")
                return
            await self._seek(offset)
        elif action == "speed":
            value = cmd.get("value", 1.0)
            if not _is_number(value):
                logger.warning(f"Ignoring speed with non-numeric value: {value!r}")
                return
            await self._set_speed(value)
        elif action == "getLapTelemetry":
            driver = cmd.get("driver", "")
            lap = cmd.get("lap", 0)
            if not isinstance(driver, str) or not isinstance(lap, int) or isinstance(lap, bool):
                logger.warning(f"Ignoring getLapTelemetry with bad args: driver={driver!r} lap={lap!r}")
                return
            await self._send_lap_telemetry(driver, lap, cmd.get("_ws"))
        elif action == "getLastLapTelemetry":
            driver = cmd.get("driver", "")
            if not isinstance(driver, str):
                logger.warning(f"Ignoring getLastLapTelemetry with bad driver: {driver!r}")
                return
            await self._send_last_lap_telemetry(driver, cmd.get("_ws"))
        elif action == "getBestLapTelemetry":
            driver = cmd.get("driver", "")
            if not isinstance(driver, str):
                logger.warning(f"Ignoring getBestLapTelemetry with bad driver: {driver!r}")
                return
            await self._send_best_lap_telemetry(driver, cmd.get("_ws"))
        else:
            logger.warning(f"Unknown command: {action}")

    async def _play(self) -> None:
        if not self._clock:
            self._pending_play = True
            return
        self._terminal = False
        self._clock.play()
        if not self._playback_task or self._playback_task.done():
            self._playback_task = asyncio.create_task(self._playback_loop())
        await self._broadcast_status()

    async def _pause(self) -> None:
        if not self._clock:
            return
        self._clock.pause()
        if self._playback_task and not self._playback_task.done():
            self._playback_task.cancel()
            try:
                await self._playback_task
            except asyncio.CancelledError:
                pass
        await self._broadcast_status()

    async def _seek(self, offset_seconds: float) -> None:
        if not self._clock or not self._db:
            return

        marks = [("start", time.perf_counter())] if logger.isEnabledFor(VERBOSE) else None

        was_playing = self._clock.state == ClockState.PLAYING
        if was_playing:
            self._clock.pause()
            if self._playback_task and not self._playback_task.done():
                self._playback_task.cancel()
                try:
                    await self._playback_task
                except asyncio.CancelledError:
                    pass

        if (self._live and self._live_ref_mono is not None
                and (not self._capture_attached
                     or live_capture.is_caught_up(self._session_path))):
            ceiling_ms = self._live_edge_ms()
            if (ceiling_ms is not None
                    and offset_seconds * 1000 >= ceiling_ms - LIVE_EDGE_SEEK_TOLERANCE_MS):
                self._ref_arm_rowid = self._db.get_max_rowid()

        if marks is not None:
            marks.append(("stop", time.perf_counter()))

        offset_seconds = max(0.0, min(offset_seconds, self._duration))
        offset_ms = int(offset_seconds * 1000)

        self._terminal = False
        self._clock.seek_to_offset(offset_seconds)

        self._last_live_rowid = self._db.get_max_rowid()
        state = self._db.get_state_at(offset_ms)

        restore_messages = []
        for topic, entry in state.items():
            restore_messages.append({
                "topic": topic,
                "data": entry["data"],
                "offset_ms": entry["offset_ms"],
            })

        if marks is not None:
            marks.append(("query", time.perf_counter()))

        await self._broadcast({
            "topic": "state:restore",
            "data": restore_messages,
            "offset_ms": offset_ms,
        })

        if marks is not None:
            marks.append(("restore", time.perf_counter()))

        await self._send_restore_extras(offset_ms)

        if marks is not None:
            marks.append(("extras", time.perf_counter()))

        self._last_offset_ms = offset_ms

        if was_playing:
            self._clock.play()
            self._playback_task = asyncio.create_task(self._playback_loop())

        await self._broadcast_status()

        await self._broadcast({
            "topic": "state:clock",
            "data": {
                "offset": self._clock.offset_seconds,
                "duration": self._duration,
                "speed": self._clock.speed,
            },
        })

        if marks is not None:
            marks.append(("resume", time.perf_counter()))
            self._log_seek(offset_seconds, len(restore_messages), marks)

    def _log_seek(self, target_s: float, rows: int, marks: list) -> None:
        logger.log(VERBOSE, "Seek %s: target %.3f s, took %.0f ms, %d state rows restored",
                   self._session_name, target_s, (marks[-1][1] - marks[0][1]) * 1000, rows)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug("Seek %s stages (ms): %s", self._session_name, ", ".join(
                f"{name}={(at - before) * 1000:.1f}" for (_, before), (name, at) in pairwise(marks)))

    async def _send_restore_extras(self, offset_ms: int, ws=None) -> None:
        """Send restore extras."""
        if not self._db:
            return

        async def _send(msg):
            if ws:
                await self._send_to_client(ws, msg)
            else:
                await self._broadcast(msg)

        try:
            by_driver: dict[str, list[int]] = {}
            for driver, lap, dlen in self._db.list_lap_telemetry(offset_ms):
                by_driver.setdefault(driver, []).append(lap)
            if by_driver:
                await _send({"topic": "telemetryAvailable", "data": by_driver})
        except Exception:
            logger.exception("Failed to send telemetry availability map")

        try:
            for m in self._db.get_topic_history(topics.RACE_CONTROL_MESSAGE, offset_ms):
                await _send({"topic": topics.RACE_CONTROL_MESSAGE, "data": m})
        except Exception:
            logger.exception("Failed to replay race control messages")

        try:
            for m in self._db.get_topic_history(topics.TEAM_RADIO, offset_ms):
                await _send({"topic": topics.TEAM_RADIO, "data": m})
        except Exception:
            logger.exception("Failed to replay team radio history")

        try:
            for topic, data in self._db.get_topic_prefix_history(topics.DRIVER_LAPS_PREFIX, offset_ms):
                await _send({"topic": topic, "data": data})
        except Exception:
            logger.exception("Failed to replay driverLaps history")

        try:
            for topic, data in self._db.get_topic_prefix_history(
                    "driverLapClassification:", offset_ms):
                await _send({"topic": topic, "data": data})
        except Exception:
            logger.exception("Failed to replay driverLapClassification history")

        try:
            rows = self._db._conn.execute(
                "SELECT offset_ms, topic, data FROM messages "
                "WHERE topic = 'event' ORDER BY offset_ms"
            ).fetchall()
            events = [{"offset_ms": r[0], "topic": r[1], "data": json.loads(r[2])}
                      for r in rows]
            await _send({"topic": "state:events", "data": events})
        except Exception:
            logger.exception("Failed to send scrubber events")

        await _send({"topic": "state:restore-done", "offset_ms": offset_ms})

    async def _send_lap_telemetry(self, driver: str, lap: int, ws=None) -> None:
        if not self._db or not driver or not lap:
            return
        data = self._db.get_telemetry(driver, lap)
        if data is None:
            return
        msg = {"topic": topics.telemetry_lap(driver, lap), "data": data}
        if ws:
            await self._send_to_client(ws, msg)
        else:
            await self._broadcast(msg)

    async def _send_last_lap_telemetry(self, driver: str, ws=None) -> None:
        if not self._db or not driver:
            return
        playback_ms = int(self._clock.offset_seconds * 1000) if self._clock else 0

        rows = self._db._conn.execute(
            "SELECT topic FROM messages WHERE topic LIKE ? AND offset_ms <= ? "
            "ORDER BY offset_ms DESC",
            (f"{topics.TELEMETRY_LAP_PREFIX}{driver}:%", playback_ms),
        ).fetchall()
        if not rows:
            return
        laps = [int(t.split(":")[2]) for (t,) in rows]

        if self._session_type == "race":
            lap = laps[0]
        else:
            cls_rows = self._db._conn.execute(
                "SELECT data FROM messages WHERE topic=? AND offset_ms <= ? "
                "ORDER BY offset_ms",
                (f"driverLapClassification:{driver}", playback_ms),
            ).fetchall()
            types: dict[int, str] = {}
            for (d,) in cls_rows:
                p = json.loads(d)
                types[p["lap"]] = p.get("type")
            lap = next((l for l in laps if types.get(l) == "PUSH"), None)
            if lap is None:
                return

        data = self._db.get_telemetry(driver, lap)
        if data is None:
            return
        msg = {"topic": topics.telemetry_lap(driver, lap), "data": data}
        if ws:
            await self._send_to_client(ws, msg)
        else:
            await self._broadcast(msg)

    async def _send_best_lap_telemetry(self, driver: str, ws=None) -> None:
        if not self._db or not driver:
            return
        playback_ms = int(self._clock.offset_seconds * 1000) if self._clock else 0
        row = self._db._conn.execute(
            "SELECT data FROM messages WHERE topic=? "
            "AND offset_ms <= ? ORDER BY offset_ms DESC LIMIT 1",
            (topics.driver_laps(driver), playback_ms),
        ).fetchone()
        if not row:
            return
        best = (json.loads(row[0]).get("bestLap") or {}).get("lap")
        if not best:
            return
        data = self._db.get_telemetry(driver, best)
        if data is None:
            return
        msg = {"topic": topics.telemetry_lap(driver, best), "data": data}
        if ws:
            await self._send_to_client(ws, msg)
        else:
            await self._broadcast(msg)

    async def _set_speed(self, speed: float) -> None:
        """Set speed."""
        if not self._clock:
            return
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            return
        self._clock.speed = max(0.1, min(speed, 10.0))
        await self._broadcast_status()

    def _data_edge_ms(self) -> Optional[int]:
        """Data edge ms."""
        is_live = getattr(self, "_live", False)
        cached = getattr(self, "_cached_data_edge_ms", None)
        if not is_live and self._preprocess_done.is_set() and cached is not None:
            return cached
        if not self._db:
            return None
        try:
            row = self._db._conn.execute(
                "SELECT MAX(offset_ms) FROM messages WHERE topic NOT IN (" + _WEATHER_MARKS + ")",
                WEATHER_TOPICS
            ).fetchone()
        except Exception:
            return None
        edge_ms = row[0] if row and row[0] else None
        if not is_live and self._preprocess_done.is_set():
            self._cached_data_edge_ms = edge_ms
        return edge_ms

    def _audio_edge_offset(self) -> Optional[float]:
        """Audio edge offset."""
        if not self._start_time:
            return None
        pdt_file = self._session_path / "pdt_map.jsonl"
        if not pdt_file.exists():
            return None
        lines = _read_tail_lines(pdt_file)
        if not lines:
            return None
        try:
            rec = json.loads(lines[-1])
            edge_pdt = _parse_timestamp(rec.get("edge_pdt_utc", ""))
            wall_ms = rec.get("wall_ms")
        except (json.JSONDecodeError, AttributeError):
            return None
        if edge_pdt is None:
            return None
        edge_s = (edge_pdt - self._start_time).total_seconds()
        if wall_ms is None:
            return self._monotone_audio_edge(edge_s)
        age_s = time.time() - wall_ms / 1000.0
        if age_s > AUDIO_EDGE_STALE_S:
            return None
        edges_s = []
        for line in lines[:-1]:
            try:
                prev = _parse_timestamp(json.loads(line).get("edge_pdt_utc", ""))
            except (json.JSONDecodeError, AttributeError):
                continue
            if prev is not None:
                edges_s.append((prev - self._start_time).total_seconds())
        edges_s.append(edge_s)
        return self._monotone_audio_edge(edge_s + _edge_growth_advance(edges_s, age_s))

    def _monotone_audio_edge(self, edge_s: float) -> float:
        high = getattr(self, "_audio_edge_high_s", None)
        if high is not None and edge_s < high:
            return high
        self._audio_edge_high_s = edge_s
        return edge_s

    def _audio_end_offset(self) -> Optional[float]:
        """Audio end offset."""
        live = self._audio_edge_offset()
        if live is not None:
            return live
        info = self._audio_info
        if not info or not self._start_time:
            return None
        segs = info.get("segments") or []
        if not segs:
            return None
        last = segs[-1]
        start = _parse_timestamp(last.get("start_utc", ""))
        dur = last.get("duration")
        if start is None or dur is None:
            return None
        return (start - self._start_time).total_seconds() + float(dur)

    def _session_ended(self) -> bool:
        if self._ended:
            return True
        if not self._db:
            return False
        try:
            for d in self._db.get_topic_history(topics.TRACK_STATUS, 1 << 62):
                if isinstance(d, dict) and d.get("message") == "SESSION ENDED":
                    self._ended = True
                    return True
        except Exception:
            logger.warning("session-ended check failed (DB read)", exc_info=True)
            return False
        return False

    def _live_ended(self) -> bool:
        if self._session_ended():
            return True
        return self._capture_attached and not live_capture.is_capturing_path(self._session_path)

    @staticmethod
    def _live_delay_ms() -> int:
        value = settings_store.get("live.delaySeconds", 5)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not value >= 0 or value == float("inf"):
            value = 5
        return int(round(value * 1000))

    def _data_now_ms(self) -> Optional[int]:
        if self._live_ref_mono is None:
            return None
        return max(0, int(round((time.monotonic() - self._live_ref_mono) * 1000)) - self._live_delay_ms())

    def _observe_live_reference(self) -> None:
        generation = live_capture.caught_up_generation(self._session_path)
        if generation != self._ref_generation:
            self._ref_generation = generation
            self._ref_arm_rowid = self._db.get_max_rowid()
        if self._ref_arm_rowid is not None:
            row = self._db._conn.execute(
                "SELECT MAX(offset_ms) FROM messages NOT INDEXED WHERE rowid > ? AND topic NOT IN ("
                + _WEATHER_MARKS + ")",
                (self._ref_arm_rowid,) + WEATHER_TOPICS
            ).fetchone()
            if row and row[0] is not None:
                self._live_ref_mono = time.monotonic() - row[0] / 1000.0
                self._ref_arm_rowid = None
                logger.info(f"{self._session_name}: live reference set from offset {row[0]} ms")

    def _live_edge_ms(self) -> Optional[int]:
        """Live edge ms."""
        data_ms = self._data_edge_ms()
        if not self._live and self._preprocess_done.is_set():
            return data_ms
        if data_ms is None:
            return None

        data_healthy = True
        audio_ms = None
        if not self._live:
            capped = max(0, data_ms)
            driver = "data-only"
        else:
            now_mono = time.monotonic()
            advanced = data_ms != getattr(self, "_last_data_ms", None)
            if advanced:
                self._last_data_ms = data_ms
                self._last_data_advance = now_mono
            data_healthy = (now_mono - self._last_data_advance) <= DATA_EDGE_STALE_S
            self._data_live = data_healthy
            self._observe_live_reference()
            audio_edge_s = self._audio_edge_offset()
            audio_ms = int(audio_edge_s * 1000) if audio_edge_s is not None else None
            if self._live_ended():
                capped = max(0, data_ms)
                driver = "ended"
            else:
                now_ms = self._data_now_ms()
                edge, driver = (data_ms, "data-edge") if now_ms is None else (now_ms, "reference")
                if audio_ms is not None and audio_ms < edge:
                    edge, driver = audio_ms, "audio-cap"
                capped = max(0, edge)
        telemetry.record(self._session_name, "cap", {
            "dataMs": data_ms, "audioMs": audio_ms, "dataHealthy": data_healthy,
            "driver": driver, "edgeMs": None, "cappedMs": capped,
        })
        return capped

    def _update_duration(self) -> None:
        edge_ms = self._live_edge_ms()
        if self._live and edge_ms is not None and self._live_ended():
            self._duration = edge_ms / 1000.0
        elif edge_ms:
            new_dur = edge_ms / 1000.0
            if new_dur > self._duration:
                self._duration = new_dur

    async def _track_duration(self) -> None:
        """Track duration."""
        try:
            while self._running:
                await asyncio.sleep(1.0)
                if not self._db:
                    continue
                self._ensure_clock()
                self._update_duration()
                await self._broadcast({"topic": "bufferEdges", "data": {
                    "dataEdge": (self._data_edge_ms() or 0) / 1000.0,
                    "audioEdge": self._audio_end_offset(),
                }})
                if self._live:
                    await self._broadcast({"topic": "streamLive",
                                           "data": {"alive": self._data_live}})
                    await self._push_scrubber_state()
                else:
                    await self._push_scrubber_state()
                    if self._preprocess_done.is_set():
                        return
        except asyncio.CancelledError:
            raise

    async def _push_scrubber_state(self) -> None:
        """Push scrubber state."""
        if not self._db:
            return
        if self._duration != self._last_pushed_dur:
            self._last_pushed_dur = self._duration
            await self._broadcast({"topic": "state:stream-progress",
                                   "data": {"duration": self._duration}})
        try:
            rows = self._db._conn.execute(
                "SELECT offset_ms, topic, data FROM messages "
                "WHERE topic = 'event' ORDER BY offset_ms"
            ).fetchall()
        except Exception:
            logger.exception("Failed to read scrubber events")
            return
        if len(rows) != self._last_ev_count:
            self._last_ev_count = len(rows)
            events = [{"offset_ms": r[0], "topic": r[1], "data": json.loads(r[2])}
                      for r in rows]
            await self._broadcast({"topic": "state:events", "data": events})

    async def _playback_loop(self) -> None:
        try:
            while self._running and self._clock and self._clock.state == ClockState.PLAYING:
                self._clock.tick()
                ceiling_ms = self._live_edge_ms()
                if ceiling_ms is not None and self._clock.offset_seconds * 1000 > ceiling_ms:
                    self._clock.seek_to_offset(ceiling_ms / 1000.0)
                target_offset_ms = int(self._clock.offset_seconds * 1000)
                prev_offset_ms = self._last_offset_ms
                scan_late = self._live or not self._preprocess_done.is_set() or self._late_tail
                self._late_tail = not self._live and not self._preprocess_done.is_set()

                if self._db:
                    read_bound = None
                    if scan_late:
                        read_bound = self._db.get_max_rowid()
                        late, self._last_live_rowid = self._db.get_late_messages(
                            self._last_live_rowid, prev_offset_ms, read_bound
                        )
                        if len(late) == 1:
                            offset, topic, data = late[0]
                            await self._broadcast({"topic": topic, "data": data, "offset_ms": offset})
                        elif late:
                            for start in range(0, len(late), 5000):
                                await self._broadcast({
                                    "topic": "batch",
                                    "data": [
                                        {"topic": topic, "data": data, "offset_ms": offset}
                                        for offset, topic, data in late[start:start + 5000]
                                    ],
                                })
                    if target_offset_ms > prev_offset_ms:
                        rows = self._db.get_messages_in_range(
                            prev_offset_ms, target_offset_ms, read_bound
                        )
                        if len(rows) == 1:
                            offset, topic, data = rows[0]
                            await self._broadcast({"topic": topic, "data": data, "offset_ms": offset})
                        elif rows:
                            await self._broadcast({
                                "topic": "batch",
                                "data": [
                                    {"topic": topic, "data": data, "offset_ms": offset}
                                    for offset, topic, data in rows
                                ],
                            })

                now_mono = time.monotonic()
                if (self._last_clock_broadcast_mono is None
                        or now_mono - self._last_clock_broadcast_mono >= CLOCK_HEARTBEAT_INTERVAL_S):
                    self._last_clock_broadcast_mono = now_mono
                    await self._broadcast({
                        "topic": "state:clock",
                        "data": {
                            "offset": self._clock.offset_seconds,
                            "duration": self._duration,
                            "speed": self._clock.speed,
                        },
                    })
                self._last_offset_ms = target_offset_ms

                if not self._live:
                    if (self._preprocess_done.is_set()
                            and target_offset_ms >= int(self._duration * 1000)):
                        self._terminal = True
                        self._clock.pause()
                        await self._broadcast_status()
                        break
                elif self._session_ended():
                    if ceiling_ms is None or target_offset_ms >= ceiling_ms:
                        self._terminal = True
                        self._clock.pause()
                        await self._broadcast_status()
                        break

                await asyncio.sleep(TICK_INTERVAL if target_offset_ms > prev_offset_ms else 0.25)

        except asyncio.CancelledError:
            raise

    async def _broadcast(self, message: dict[str, Any]) -> None:
        if not self._clients:
            return

        data = json.dumps(message)
        disconnected = []

        for client_id, ws in list(self._clients.items()):
            try:
                await ws.send_text(data)
                comm_log.log("out", client_id, data)
            except Exception as e:
                disconnected.append(client_id)
                logger.log(VERBOSE, "Send to client %s failed: %s", client_id, type(e).__name__)

        for client_id in disconnected:
            self._clients.pop(client_id, None)

        if logger.isEnabledFor(logging.DEBUG):
            self._count_frame()

    def _count_frame(self) -> None:
        now = time.monotonic()
        mark = getattr(self, "_frame_mark", None)
        if mark is None:
            self._frame_mark, self._frames = now, 0
            return
        self._frames += 1
        if now - mark >= 1.0:
            logger.debug("Broadcast %s: %.1f frames/s to %d client(s)",
                         self._session_name, self._frames / (now - mark), len(self._clients))
            self._frame_mark, self._frames = now, 0

    async def _send_to_client(self, ws: WebSocket, message: dict[str, Any]) -> None:
        try:
            data = json.dumps(message)
            await ws.send_text(data)
            comm_log.log("out", "client", data)
        except Exception as e:
            logger.log(VERBOSE, "Send to a client failed: %s", type(e).__name__)

    async def _broadcast_status(self) -> None:
        await self._broadcast({
            "topic": "state:status",
            "data": {
                "isPlaying": self._clock.state == ClockState.PLAYING if self._clock else False,
                "speed": self._clock.speed if self._clock else 1.0,
                "offset": self._clock.offset_seconds if self._clock else 0.0,
                "duration": self._duration,
                "finished": self._terminal,
            },
        })

    def _get_duration(self) -> float:
        return self._duration

    def _build_audio_segments(self) -> list:
        """Build audio segments."""
        import subprocess
        rotated = sorted(self._session_path.glob("commentary.[0-9][0-9][0-9].aac"))
        current = self._session_path / "commentary.aac"
        segs = list(rotated) + ([current] if current.exists() else [])
        cache = getattr(self, "_rotated_probe_cache", None)
        if cache is None:
            cache = self._rotated_probe_cache = {}
        out: list[dict[str, Any]] = []
        for seg in segs:
            if seg.name == "commentary.aac":
                info = self._session_path / "audio_info.json"
            else:
                info = self._session_path / f"audio_info.{seg.name.split('.')[1]}.json"
            start_utc = None
            if info.exists():
                try:
                    parsed = json.loads(info.read_text())
                    start_utc = parsed.get("start_utc") if isinstance(parsed, dict) else None
                except (ValueError, OSError):
                    pass
            key = None
            if seg.name != "commentary.aac":
                try:
                    st = seg.stat()
                    key = (str(seg), st.st_size, st.st_mtime_ns)
                except OSError:
                    pass
            dur = cache.get(key, 0.0) if key else 0.0
            if dur <= 0:
                try:
                    p = subprocess.run(
                        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                         "-of", "default=noprint_wrappers=1:nokey=1", str(seg)],
                        capture_output=True, text=True, timeout=10)
                    dur = float(p.stdout.strip() or 0)
                except (subprocess.SubprocessError, ValueError, FileNotFoundError):
                    dur = 0.0
                if key and dur > 0:
                    cache[key] = dur
            out.append({"start_utc": start_utc, "duration": dur})
        return out

    async def _live_rates_loop(self) -> None:
        """Live rates loop."""
        import time as _time
        live = self._session_path / "live.jsonl"
        audio = self._session_path / "commentary.aac"

        def _size(p: Path) -> int:
            try:
                return p.stat().st_size if p.exists() else 0
            except OSError:
                return 0

        last_d, last_a, last_t = _size(live), _size(audio), _time.monotonic()
        while self._running:
            try:
                await asyncio.sleep(2.0)
            except asyncio.CancelledError:
                return
            now = _time.monotonic()
            dt = now - last_t
            last_t = now
            d, a = _size(live), _size(audio)
            d_bps = max(0, d - last_d) / dt if dt > 0 else 0.0
            a_bps = max(0, a - last_a) / dt if dt > 0 else 0.0
            last_d, last_a = d, a
            try:
                await self._broadcast({
                    "topic": "status:rates",
                    "data": {"dataBps": d_bps, "audioBps": a_bps,
                             "cacheBytes": self._cache_bytes()},
                })
            except Exception:
                pass

            if self._audio_info is None:
                try:
                    await self._load_audio_info()
                    if self._audio_info is not None:
                        info = await asyncio.to_thread(self._build_audio_info_for_client)
                        if info:
                            logger.info("Live audio became available — notifying clients")
                            await self._broadcast({"topic": "session:audio", "data": info})
                except Exception:
                    logger.exception("live audio-availability check failed")

            elif self._live:
                await self._refresh_live_audio_map()

    def _audio_map_marker(self) -> tuple:
        rotations = len(list(self._session_path.glob("commentary.[0-9][0-9][0-9].aac")))
        try:
            info = (self._session_path / "audio_info.json").read_bytes()
        except OSError:
            info = None
        return rotations, info

    async def _refresh_live_audio_map(self) -> None:
        """Refresh live audio map."""
        self._audio_map_tick = getattr(self, "_audio_map_tick", 0) + 1
        try:
            marker = await asyncio.to_thread(self._audio_map_marker)
            seen = getattr(self, "_audio_map_seen", None)
            if seen is None and _last_segment_complete(self._audio_info.get("segments") or []):
                self._audio_map_seen = seen = marker
            if marker == seen and self._audio_map_tick % 15 != 0:
                return
            segs = await asyncio.to_thread(self._build_audio_segments)
            if _last_segment_complete(segs):
                self._audio_map_seen = marker
            if segs and segs != self._audio_info.get("segments"):
                self._audio_info["segments"] = segs
                info = await asyncio.to_thread(self._build_audio_info_for_client)
                if info:
                    await self._broadcast({"topic": "session:audio", "data": info})
        except Exception:
            logger.exception("live audio segment-map refresh failed")

    def _cache_bytes(self) -> int:
        """Cache bytes."""
        total = 0
        try:
            for f in self._session_path.rglob("*"):
                if f.is_file():
                    try:
                        total += f.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def _build_audio_info_for_client(self) -> Optional[dict[str, Any]]:
        if not self._audio_info:
            return None
        info = dict(self._audio_info)
        br = self._audio_bitrate_kbps()
        if br:
            info["bitrateKbps"] = br
        return info

    def _audio_bitrate_kbps(self) -> Optional[int]:
        """Audio bitrate kbps."""
        import subprocess
        seg = self._session_path / "commentary.aac"
        if not seg.exists() or seg.stat().st_size == 0:
            rotated = sorted(self._session_path.glob("commentary.[0-9][0-9][0-9].aac"))
            if not rotated:
                return None
            seg = rotated[-1]
        try:
            p = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=bit_rate",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(seg)],
                capture_output=True, text=True, timeout=10)
            br = int(p.stdout.strip() or 0)
            return round(br / 1000) if br > 0 else None
        except (subprocess.SubprocessError, ValueError, FileNotFoundError, OSError):
            return None


publisher_key_rejected: set[Path] = set()
KEY_REJECTED_MESSAGE = {"topic": "publisherStatus", "data": {"keyRejected": True}}


class SessionManager:
    def __init__(self, cache_dir: Optional[str] = None):
        self._cache_dir = Path(cache_dir) if cache_dir else CACHE_DIR
        self._engines: dict[str, SessionEngine] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get_or_create(self, session_name: str, live: bool = False) -> SessionEngine:
        lock = self._locks.setdefault(session_name, asyncio.Lock())
        async with lock:
            if session_name in self._engines:
                engine = self._engines[session_name]
                if engine.client_count > 0 or engine._live or not engine._ever_had_client:
                    return engine
                await engine.stop()
                del self._engines[session_name]

            session_path = self._find_session_path(session_name)
            if not session_path:
                raise ValueError(f"Session not found: {session_name}")

            session_type = self._infer_session_type(session_path)

            engine = SessionEngine(session_path, session_name, session_type, live=live)
            await engine.start()
            self._engines[session_name] = engine
            return engine

    @staticmethod
    def _infer_session_type(session_path: Path) -> str:
        name = session_path.name.lower()
        if "qualifying" in name or "shootout" in name:
            return "qualifying"
        if name in ("race", "sprint"):
            return "race"
        return "practice"

    async def remove(self, session_name: str, engine: Optional["SessionEngine"] = None) -> None:
        lock = self._locks.setdefault(session_name, asyncio.Lock())
        async with lock:
            current = self._engines.get(session_name)
            if current is None:
                return
            if engine is not None and current is not engine:
                return
            del self._engines[session_name]
            await current.stop()

    async def cleanup_empty(self) -> None:
        """Cleanup empty."""
        empty = [
            (name, engine) for name, engine in self._engines.items()
            if engine.client_count == 0 and not engine._live and engine._ever_had_client
        ]
        for name, engine in empty:
            await self.remove(name, engine)

    async def report_key_rejected(self, session_path: Path) -> None:
        publisher_key_rejected.add(session_path)
        for engine in list(self._engines.values()):
            if engine._session_path == session_path:
                await engine._broadcast(KEY_REJECTED_MESSAGE)

    async def broadcast_for_event(self, year: int, cache_key: str, message: dict) -> None:
        """Broadcast for event."""
        prefix = event_key_service.session_id_prefix(year, cache_key)
        for name, engine in list(self._engines.items()):
            if name.startswith(prefix):
                await engine._broadcast(message)

    def _find_session_path(self, session_name: str) -> Optional[Path]:
        """Find session path."""
        parsed = event_key_service.parse_session_id(session_name)
        if parsed is not None:
            year, cache_key, session = parsed
            session_dir = event_key_service.session_path(self._cache_dir, year, cache_key, session)
            if session_dir.is_dir():
                return session_dir

        legacy_path = event_key_service.legacy_session_path(self._cache_dir, session_name)
        if legacy_path is not None and event_key_service.holds_capture(legacy_path):
            return legacy_path

        return None


session_manager = SessionManager()
