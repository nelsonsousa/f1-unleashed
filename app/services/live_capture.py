"""Live capture."""

import asyncio
import json
import logging
import os
import signal
import subprocess
import time
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from app import settings
from app.log_levels import VERBOSE
from app.config import CACHE_DIR
from app.processing.file_reader import parse_scheduled_start_utc
from app.processing.preprocessor import SessionPreProcessor, run_end_of_session_analysis
from app.services.livetiming_fetcher import LIVE_MARKER_FILENAME
from app.services.signalr_client import F1SignalRClient
from app.services import event_key_service
from app.services.weather_forecast import forecast_capture
from app.services.weather_radar import radar_capture
from app.services.audio_pdt_tracker import _pdt_num
from app.services.audio_gate import AudioGate, END_SILENCE_S

logger = logging.getLogger(__name__)

def _log_task_exception(task: "asyncio.Task") -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("background task failed", exc_info=exc)


def _live_capture_num(key: str, default):
    val = settings.get(f"liveCapture.{key}", default)
    try:
        return type(default)(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def _norm_session_type(name: str) -> str:
    n = (name or "").lower()
    if "practice" in n:
        return "practice"
    if "qualifying" in n or "shootout" in n:
        return "qualifying"
    return "race"


def kill_orphan_ffmpeg(cache_root: Optional[str] = None) -> None:
    needle = f"{cache_root or CACHE_DIR}/"
    try:
        out = subprocess.check_output(
            ["pgrep", "-fl", "ffmpeg.*commentary.aac"], text=True
        )
    except subprocess.CalledProcessError:
        return
    except FileNotFoundError:
        logger.warning("pgrep not available; skipping orphan ffmpeg sweep")
        return

    killed = 0
    for line in out.splitlines():
        try:
            pid_str, cmd = line.split(maxsplit=1)
            if needle not in cmd:
                continue
            pid = int(pid_str)
            if pid == os.getpid():
                continue
            os.kill(pid, signal.SIGTERM)
            killed += 1
            logger.info(f"Killed orphan ffmpeg pid={pid}")
        except (ValueError, ProcessLookupError, PermissionError) as e:
            logger.debug(f"Skipping a pgrep line: {type(e).__name__}")
    if killed:
        logger.info(f"Orphan ffmpeg sweep killed {killed} process(es)")


class CaptureStatus(str, Enum):
    IDLE = "idle"
    CONNECTING = "connecting"
    CAPTURING = "capturing"
    COMPLETED = "completed"
    ERROR = "error"


class LiveCaptureService:
    _SIGNALR_CHECK_S = 15

    _AUDIO_MAX_S = 6 * 3600
    _AUDIO_URL_SCHEMES = ("http", "https")

    def __init__(self, cache_dir: Optional[str] = None):
        self.session_info_listeners: list = []
        self._info_seen = False
        self.cache_dir = Path(cache_dir) if cache_dir else CACHE_DIR
        self._captures: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._audio_process: Optional[subprocess.Popen] = None
        self._audio_url: Optional[str] = None
        self._audio_stream_url: Optional[str] = None
        self._audio_start_pending: Optional[Path] = None
        self._radio_static_path: Optional[str] = None
        self._radio_seen: set[str] = set()
        self._radio_pending: list[dict] = []
        self._radio_tasks: set[asyncio.Task] = set()
        self._analysis_tasks: set[asyncio.Task] = set()
        self._capture_session_type: Optional[str] = None
        self._pdt_tracker = None
        self._audio_gate: Optional[AudioGate] = None
        self._sound_heard = False
        self._audio_done = False
        self._finalised_seen = False
        self._ends_seen = False
        self._archive_complete = False
        self._active_preprocessor: Optional[SessionPreProcessor] = None
        self._caught_up_generations: dict[Path, int] = {}
        self._caught_up_state: dict[Path, bool] = {}
        self._lingering: dict[Path, dict] = {}

    def _preprocessor_grace_s(self) -> float:
        return _live_capture_num("preprocessorGraceMinutes", 20.0) * 60

    async def _claim_lingering(self, cache_path: Path):
        entry = self._lingering.pop(Path(cache_path).resolve(), None)
        if entry is None:
            return None
        entry["timer"].cancel()
        preprocessor, task = entry["preprocessor"], entry["task"]
        if preprocessor.failed or task.done():
            await self._finalise_preprocessor(entry["session_id"], preprocessor, task)
            return None
        logger.info(f"DB preprocessor re-attached for {cache_path}")
        return preprocessor, task

    async def _finalise_preprocessor(self, session_id: str, preprocessor, preprocess_task) -> None:
        await preprocessor.stop()
        try:
            await preprocess_task
        except Exception:
            logger.exception(f"DB preprocessor error for capture {session_id}")
        preprocessor.close()
        logger.info(f"DB preprocessor finalized for capture {session_id}")

    async def _finalise_lingering(self, entry: dict) -> None:
        self._lingering.pop(entry["key"], None)
        if entry["timer"] is not asyncio.current_task():
            entry["timer"].cancel()
        await self._finalise_preprocessor(
            entry["session_id"], entry["preprocessor"], entry["task"])
        await self._cleanup_session_files(entry["cache_path"], entry["stype"])

    async def _linger_expire(self, entry: dict, grace_s: float) -> None:
        await asyncio.sleep(grace_s)
        logger.info(f"DB preprocessor grace expired without re-attach: {entry['cache_path']}")
        await self._finalise_lingering(entry)

    def _start_linger(self, session_id: str, cache_path: Path, preprocessor, preprocess_task) -> None:
        entry = {
            "key": Path(cache_path).resolve(),
            "session_id": session_id,
            "cache_path": cache_path,
            "preprocessor": preprocessor,
            "task": preprocess_task,
            "stype": self._capture_session_type,
        }
        grace_s = self._preprocessor_grace_s()
        entry["timer"] = asyncio.create_task(self._linger_expire(entry, grace_s))
        entry["timer"].add_done_callback(_log_task_exception)
        self._lingering[entry["key"]] = entry
        logger.info(
            f"DB preprocessor lingering for {cache_path} (grace {grace_s:.0f}s)")

    async def _cleanup_session_files(self, cache_path: Path, stype) -> None:
        if stype and not settings.get(f"keepFiles.{stype}", True):
            import shutil
            try:
                await asyncio.to_thread(shutil.rmtree, cache_path)
                logger.info(f"keepFiles off — removed session cache {cache_path}")
            except OSError as e:
                logger.warning(f"keepFiles cleanup failed: {e}")

    def is_caught_up(self, cache_path: Path) -> bool:
        return self._caught_up_state.get(Path(cache_path).resolve(), True)

    def _mark_replaying(self, cache_path: Path) -> None:
        logger.log(VERBOSE, "DB preprocessor replaying the capture backlog: %s", cache_path)
        self._caught_up_state[Path(cache_path).resolve()] = False

    def caught_up_generation(self, cache_path: Path) -> int:
        return self._caught_up_generations.get(Path(cache_path).resolve(), 0)

    def _caught_up_callback(self, cache_path: Path):
        key = Path(cache_path).resolve()

        def _mark() -> None:
            self._caught_up_state[key] = True
            self._caught_up_generations[key] = self._caught_up_generations.get(key, 0) + 1
            logger.info(f"DB preprocessor caught up with the capture backlog: {cache_path}")

        return _mark

    def _set_session_type(self, session_id: str, capture: dict, stream_type: str) -> None:
        previous = capture.get("session_type")
        if stream_type != previous:
            logger.log(VERBOSE, "Capture %s: session type %s -> %s", session_id, previous, stream_type)
        capture["session_type"] = stream_type

    def _log_capture_summary(self, session_id: str, messages: int, queued: int) -> None:
        now = time.monotonic()
        mark = getattr(self, "_summary_mark", None)
        if mark is None:
            self._summary_mark = now
        elif now - mark >= 10.0:
            logger.debug("Capture %s: %d messages, %d queued", session_id, messages, queued)
            self._summary_mark = now

    def _generate_session_id(self) -> str:
        import uuid
        return str(uuid.uuid4())[:8]

    async def start_live(
        self,
        year: int,
        cache_key: str,
        session_type: str,
        session_name: str = "",
        scheduled_window: Optional[tuple] = None,
    ) -> tuple[str, bool]:
        """Start live."""
        for sid, task in self._tasks.items():
            if not task.done():
                logger.warning(
                    "start_live refused: capture %s is already active; only one live "
                    "capture runs at a time", sid)
                return sid, False

        session_id = self._generate_session_id()

        cache_path = event_key_service.session_path(
            self.cache_dir, year, cache_key, session_name or session_type)
        cache_path.mkdir(parents=True, exist_ok=True)

        self._captures[session_id] = {
            "status": CaptureStatus.CONNECTING,
            "cache_path": cache_path,
            "message_count": 0,
            "error": None,
            "session_type": session_type,
            "scheduled_window": scheduled_window,
            "cache_key": cache_key,
        }

        self._tasks[session_id] = asyncio.create_task(
            self._capture_loop(session_id, cache_path)
        )

        forecast_capture.start(cache_path, cache_key)

        return session_id, True

    def cache_path_for(self, session_id: str):
        cap = self._captures.get(session_id)
        return cap.get("cache_path") if cap else None

    async def _capture_loop(self, session_id: str, cache_path: Path) -> None:
        signalr_client = None
        capture = self._captures[session_id]
        preprocessor: Optional[SessionPreProcessor] = None
        preprocess_task: Optional[asyncio.Task] = None

        try:
            logger.info(f"Starting live capture {session_id} -> {cache_path}")

            is_race = _norm_session_type(capture.get("session_type") or "") == "race"
            signalr_client = F1SignalRClient(
                cache_path=cache_path,
                timeout=0,
                is_race=is_race,
                scheduled_window=capture.get("scheduled_window"),
            )

            loop = asyncio.get_event_loop()
            message_queue = signalr_client.start(loop)
            self._signalr_client = signalr_client

            capture["status"] = CaptureStatus.CAPTURING
            logger.info(f"Live capture started: {session_id}")

            self._last_non_heartbeat_ts = time.monotonic()
            self._finalised_seen = False
            self._sound_heard = False
            self._audio_done = False
            self._ends_seen = False
            self._archive_complete = False
            self._info_seen = False
            self._radio_static_path = None
            self._radio_seen = set()
            self._radio_pending = []
            self._capture_session_type = _norm_session_type(capture.get("session_type") or "")
            self._audio_scheduled = False
            self._audio_stream_url = None
            self._audio_start_pending = None
            audio_watchdog = asyncio.create_task(
                self._audio_session_end_watchdog(cache_path)
            )
            audio_stale_watchdog = asyncio.create_task(
                self._audio_stale_watchdog(cache_path)
            )
            signalr_stall_watchdog = asyncio.create_task(
                self._signalr_stall_watchdog(signalr_client)
            )

            while capture["status"] == CaptureStatus.CAPTURING:
                try:
                    message = await asyncio.wait_for(message_queue.get(), timeout=30.0)

                    if logger.isEnabledFor(logging.DEBUG):
                        self._log_capture_summary(session_id, signalr_client.message_count, message_queue.qsize())

                    if message.get("type") == "status":
                        status = message.get("status")
                        if status == "reconnecting":
                            logger.warning("SignalR reconnecting…")
                        elif status == "disconnected":
                            logger.info("SignalR disconnected (terminal)")
                            break
                    elif message.get("type") == "error":
                        logger.error(f"SignalR error: {message.get('message')}")
                    elif message.get("type") == "timing":
                        capture["message_count"] = signalr_client.message_count

                        topic = message.get("topic")
                        if topic and topic != "Heartbeat":
                            self._last_non_heartbeat_ts = time.monotonic()
                        if topic == "ArchiveStatus" and isinstance(message.get("data"), dict):
                            archive = message["data"].get("Status")
                            marker = cache_path / LIVE_MARKER_FILENAME
                            if archive == "Generating":
                                if not marker.exists():
                                    marker.touch()
                                    logger.info(f"ArchiveStatus Generating - recording, created {marker}")
                                radar_capture.start(cache_path, capture.get("cache_key") or "")
                            elif archive == "Complete":
                                logger.info("ArchiveStatus Complete - session finished, stopping the capture")
                                marker.unlink(missing_ok=True)
                                self._archive_complete = True
                                break
                        if (not self._finalised_seen and topic == "SessionStatus"
                                and isinstance(message.get("data"), dict)
                                and message["data"].get("Status") == "Finalised"):
                            self._finalised_seen = True
                            logger.info(
                                "SessionStatus=Finalised: audio will stop after one minute of silence")
                        if (not self._ends_seen and topic == "SessionStatus"
                                and isinstance(message.get("data"), dict)
                                and message["data"].get("Status") == "Ends"):
                            self._ends_seen = True
                            logger.info("SessionStatus=Ends: kicking off end-of-session analysis")
                            _atask = asyncio.create_task(run_end_of_session_analysis(cache_path))
                            self._analysis_tasks.add(_atask)
                            _atask.add_done_callback(self._analysis_tasks.discard)
                            _atask.add_done_callback(_log_task_exception)

                        if preprocessor is None and topic == "SessionInfo" \
                                and (cache_path / "live.jsonl").exists():
                            claimed = await self._claim_lingering(cache_path)
                            if claimed is not None:
                                preprocessor, preprocess_task = claimed
                                self._active_preprocessor = preprocessor
                            else:
                                scheduled_start_utc = parse_scheduled_start_utc(
                                    message.get("data") if isinstance(message.get("data"), dict) else {})
                                preprocessor = SessionPreProcessor(
                                    cache_path, "", scheduled_start_utc=scheduled_start_utc)
                                self._active_preprocessor = preprocessor
                                self._mark_replaying(cache_path)
                                preprocess_task = asyncio.create_task(
                                    preprocessor.run(
                                        tail_follow=True,
                                        on_caught_up=self._caught_up_callback(cache_path))
                                )
                                logger.info(
                                    f"DB preprocessor started for capture {session_id} "
                                    f"(scheduled_start_utc={scheduled_start_utc})")

                        if topic == "SessionInfo" and isinstance(message.get("data"), dict):
                            stream_type = message["data"].get("Type")
                            if stream_type:
                                self._set_session_type(session_id, capture, stream_type)
                                self._capture_session_type = _norm_session_type(stream_type)
                            stream_name = message["data"].get("Name")
                            if stream_name and event_key_service.sanitize_session_name(stream_name) != cache_path.name:
                                logger.warning(
                                    f"Stream session name {stream_name!r} differs from capture folder {cache_path.name!r}")

                        if topic == "SessionInfo" and isinstance(message.get("data"), dict):
                            first_info = not self._info_seen
                            self._info_seen = True
                            for listener in list(self.session_info_listeners):
                                try:
                                    await listener(message["data"], first_info)
                                except Exception as e:
                                    logger.error(f"SessionInfo listener failed: {e}")

                        if topic == "SessionInfo":
                            self._capture_radio_static_path(message.get("data"), cache_path)
                            self._schedule_audio_start(message.get("data"), cache_path)
                        elif topic == "AudioStreams":
                            self._handle_audio_streams(message.get("data"))
                        elif topic == "TeamRadio":
                            self._handle_team_radio(message.get("data"), cache_path)

                except asyncio.TimeoutError:
                    if not signalr_client.is_alive:
                        logger.warning("SignalR capture thread ended")
                        break

            while self.audio_holding():
                await asyncio.sleep(1)

            capture["status"] = CaptureStatus.COMPLETED
            logger.info(
                f"Live capture completed: {session_id}, "
                f"{signalr_client.message_count} messages"
            )

        except asyncio.CancelledError:
            logger.info(f"Live capture cancelled: {session_id}")
            raise

        except Exception as e:
            logger.error(f"Live capture error: {e}", exc_info=True)
            capture["status"] = CaptureStatus.ERROR
            capture["error"] = str(e)

        finally:
            self._stop_weather_captures(cache_path)
            try:
                audio_watchdog.cancel()
            except NameError:
                pass
            try:
                audio_stale_watchdog.cancel()
            except NameError:
                pass
            try:
                signalr_stall_watchdog.cancel()
            except NameError:
                pass
            await asyncio.to_thread(self._stop_audio, cache_path)
            if signalr_client:
                await asyncio.to_thread(signalr_client.stop)
            if getattr(self, "_signalr_client", None) is signalr_client:
                self._signalr_client = None

            if preprocessor is None and (cache_path / "live.jsonl").exists():
                claimed = await self._claim_lingering(cache_path)
                if claimed is not None:
                    preprocessor, preprocess_task = claimed
                else:
                    logger.warning(
                        f"DB preprocessor never started for capture {session_id} "
                        f"(no SessionInfo seen) — building without a scheduled-start gate")
                    preprocessor = SessionPreProcessor(cache_path, "")
                    self._mark_replaying(cache_path)
                    preprocess_task = asyncio.create_task(preprocessor.run(
                        tail_follow=True, on_caught_up=self._caught_up_callback(cache_path)))

            lingering = False
            if preprocessor is not None:
                if self._ends_seen or self._archive_complete:
                    await self._finalise_preprocessor(session_id, preprocessor, preprocess_task)
                else:
                    self._start_linger(session_id, cache_path, preprocessor, preprocess_task)
                    lingering = True

            if self._active_preprocessor is preprocessor:
                self._active_preprocessor = None

            if not lingering:
                await self._cleanup_session_files(cache_path, self._capture_session_type)

    def _capture_radio_static_path(self, data, cache_path: Path) -> None:
        if not isinstance(data, dict):
            return
        if self._capture_session_type is None and (data.get("Type") or data.get("Name")):
            self._capture_session_type = _norm_session_type(
                data.get("Type") or data.get("Name"))
        if self._radio_static_path or not data.get("Path"):
            return
        self._radio_static_path = data["Path"]
        if self._radio_pending:
            pending, self._radio_pending = self._radio_pending, []
            self._spawn_radio_download(cache_path, pending)

    def _handle_team_radio(self, data, cache_path: Path) -> None:
        stype = self._capture_session_type
        if stype and not settings.get(f"teamRadio.{stype}", True):
            return
        from app.services import team_radio
        new = [c for c in team_radio.extract_captures(data)
               if c.get("Path") and c["Path"] not in self._radio_seen]
        if not new:
            return
        for c in new:
            self._radio_seen.add(c["Path"])
        if not self._radio_static_path:
            self._radio_pending.extend(new)
            return
        self._spawn_radio_download(cache_path, new)

    def _spawn_radio_download(self, cache_path: Path, captures: list) -> None:
        from app.services import team_radio
        task = asyncio.create_task(
            team_radio.download_captures(cache_path, self._radio_static_path, captures))
        self._radio_tasks.add(task)
        task.add_done_callback(self._radio_tasks.discard)
        task.add_done_callback(_log_task_exception)

    def is_signalr_connected(self) -> bool:
        client = getattr(self, "_signalr_client", None)
        return bool(client is not None and client.is_connected and client.session_live)

    def signalr_state(self) -> dict:
        client = getattr(self, "_signalr_client", None)
        connected = bool(client is not None and client.is_connected)
        return {"connected": connected, "session_live": bool(connected and client.session_live)}

    def get_session_type(self, session_id: str):
        capture = self._captures.get(session_id)
        return capture.get("session_type") if capture else None

    def session_ended(self) -> bool:
        return self._ends_seen

    def archive_complete(self) -> bool:
        return self._archive_complete

    def audio_holding(self) -> bool:
        process, gate = self._audio_process, self._audio_gate
        return bool(self._finalised_seen and gate is not None and not gate.ended
                    and process is not None and process.poll() is None)

    def _current_stream_lag_s(self) -> float:
        """Current stream lag s."""
        preprocessor = self._active_preprocessor
        return preprocessor.stream_lag_s if preprocessor is not None else 0.0

    def _start_audio(self, url: str, cache_path: Path, stream_utc: str = None) -> None:
        if self._finalised_seen or self._ends_seen or self._audio_done:
            logger.info("Session Finalised/Ends: not (re)starting audio capture")
            return
        self._stop_audio(cache_path)

        output_path = cache_path / "commentary.aac"
        self._rotate_audio_segment(cache_path)

        def write_info(buffered_s: float) -> None:
            start = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=buffered_s)
            with open(cache_path / "audio_info.json", "w", encoding="utf-8") as f:
                json.dump({
                    "url": url,
                    "start_utc": start.replace(microsecond=0).isoformat() + "Z",
                    "file": "commentary.aac",
                }, f, indent=2)

        audio_log = None
        try:
            audio_log = open(cache_path / "audio_ffmpeg.log", "wb")
            self._audio_process = subprocess.Popen(
                [
                    "ffmpeg", "-nostdin", "-hide_banner",
                    "-loglevel", "verbose",
                    "-reconnect", "1",
                    "-reconnect_streamed", "1",
                    "-reconnect_delay_max", "30",
                    "-live_start_index", str(-_pdt_num("liveStartIndex", 3)),
                    "-i", url,
                    "-c", "copy",
                    "-flush_packets", "1",
                    "-f", "adts",
                    "-metadata", f"comment={output_path}",
                    "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=audio_log,
            )
            self._audio_url = url
            logger.info(f"Listening to audio: {url} -> {output_path}")

            gate = AudioGate(output_path, finalised_fn=lambda: self._finalised_seen,
                             on_onset=write_info, heard_before=self._sound_heard)
            gate.start(self._audio_process.stdout)
            self._audio_gate = gate

            try:
                from app.services.audio_pdt_tracker import PdtTracker
                self._pdt_tracker = PdtTracker(
                    url, cache_path, stream_lag_fn=self._current_stream_lag_s, gate=gate)
                self._pdt_tracker.start()
            except Exception as e:
                logger.warning(f"PdtTracker did not start: {e}")
                self._pdt_tracker = None

        except FileNotFoundError:
            logger.warning("ffmpeg not found — audio recording disabled")
            self._audio_process = None
        except Exception as e:
            logger.error(f"Failed to start audio recording: {e}")
            self._audio_process = None
        finally:
            if audio_log is not None:
                audio_log.close()

    @staticmethod
    def _rotate_audio_segment(cache_path: Path) -> None:
        current = cache_path / "commentary.aac"
        if not current.exists() or current.stat().st_size == 0:
            return
        idx = 1
        while True:
            candidate = cache_path / f"commentary.{idx:03d}.aac"
            if not candidate.exists():
                break
            idx += 1
        try:
            current.rename(candidate)
            logger.info(f"Rotated existing audio → {candidate.name}")
        except Exception as e:
            logger.error(f"Failed to rotate audio segment: {e}")
            return
        info = cache_path / "audio_info.json"
        if info.exists():
            try:
                info.rename(cache_path / f"audio_info.{idx:03d}.json")
            except Exception as e:
                logger.warning(f"Failed to rotate audio_info: {e}")
        ledger = cache_path / "pdt_ledger.json"
        if ledger.exists():
            try:
                ledger.rename(cache_path / f"pdt_ledger.{idx:03d}.json")
            except Exception as e:
                logger.warning(f"Failed to rotate pdt_ledger: {e}")

    @staticmethod
    def _scheduled_start_utc(session_info: dict):
        return parse_scheduled_start_utc(session_info)

    @classmethod
    def _audio_url_from_streams(cls, data) -> Optional[str]:
        streams = data.get("Streams") if isinstance(data, dict) else None
        if not isinstance(streams, list):
            return None
        usable = [s for s in streams
                  if isinstance(s, dict) and isinstance(s.get("Uri"), str) and s["Uri"].strip()]
        if not usable:
            return None
        chosen = next((s for s in usable if s.get("Language") == "en"), usable[0])
        uri = chosen["Uri"].strip()
        try:
            parts = urlsplit(uri)
            host = parts.hostname
        except ValueError:
            parts, host = None, None
        if parts is None or parts.scheme.lower() not in cls._AUDIO_URL_SCHEMES or not host:
            scheme = parts.scheme[:16] if parts is not None else ""
            logger.warning(
                f"AudioStreams Uri rejected: only http and https with a host are accepted "
                f"(scheme={scheme!r})")
            return None
        return uri

    def _handle_audio_streams(self, data) -> None:
        url = self._audio_url_from_streams(data)
        if url is None:
            return
        self._audio_stream_url = url
        parts = urlsplit(url)
        logger.info(f"AudioStreams audio URL learned: {parts.scheme}://{parts.hostname}{parts.path}")
        pending = self._audio_start_pending
        if pending is not None:
            self._audio_start_pending = None
            self._start_audio(url, pending)

    def _start_audio_when_url_known(self, cache_path: Path) -> None:
        url = self._audio_stream_url
        if url is None:
            self._audio_start_pending = cache_path
            logger.warning(
                "Audio start due but no AudioStreams URL received yet: "
                "audio will start when the feed delivers one")
            return
        self._audio_start_pending = None
        self._start_audio(url, cache_path)

    def _schedule_audio_start(self, data, cache_path: Path) -> None:
        if self._audio_scheduled or not isinstance(data, dict):
            return
        self._audio_scheduled = True
        stype = self._capture_session_type
        if stype and not settings.get(f"audio.{stype}", True):
            logger.info(f"Audio capture disabled for {stype} (settings)")
            return
        self._start_audio_when_url_known(cache_path)

    async def _audio_session_end_watchdog(self, cache_path: Path) -> None:
        """Audio session end watchdog."""
        start = time.monotonic()
        audio_seen = False
        while True:
            try:
                await asyncio.sleep(_live_capture_num("audioWatchdog.checkIntervalSeconds", 10))
            except asyncio.CancelledError:
                return

            running = self._audio_process is not None and self._audio_process.poll() is None
            gate = self._audio_gate
            if gate is not None and (gate.ended or (
                    running and self._finalised_seen and gate.idle_s() >= END_SILENCE_S)):
                gate.ended = True
                await asyncio.to_thread(self._stop_audio, cache_path)
                return
            if running:
                audio_seen = True
            elif audio_seen and gate is None:
                return
            else:
                continue

            if time.monotonic() - start >= self._AUDIO_MAX_S:
                logger.info(
                    f"Stopping audio for {cache_path.name}: max-duration backstop "
                    f"({self._AUDIO_MAX_S // 3600} h, no SessionStatus=Ends seen)")
                await asyncio.to_thread(self._stop_audio, cache_path)
                return

    async def _audio_stale_watchdog(self, cache_path: Path) -> None:
        output = cache_path / "commentary.aac"
        try:
            await asyncio.sleep(_live_capture_num("audioWatchdog.staleSeconds", 90))
        except asyncio.CancelledError:
            return
        last_size, last_grow = -1, time.monotonic()
        while True:
            try:
                await asyncio.sleep(_live_capture_num("audioWatchdog.checkIntervalSeconds", 10))
            except asyncio.CancelledError:
                return
            if not self._audio_url or not self._audio_process:
                last_size, last_grow = -1, time.monotonic()
                continue
            gate = self._audio_gate
            try:
                if gate is not None:
                    size = gate.bytes_received
                else:
                    size = output.stat().st_size if output.exists() else 0
            except OSError:
                size = 0
            now = time.monotonic()
            if size > last_size:
                last_size, last_grow = size, now
                continue
            if (now - last_grow) < _live_capture_num("audioWatchdog.staleSeconds", 90):
                continue
            if (now - getattr(self, "_last_non_heartbeat_ts", now)) > _live_capture_num(
                    "audioWatchdog.windDownSeconds", 600):
                continue
            url = self._audio_url
            logger.warning(
                f"Audio download stalled for {cache_path.name} "
                f"({now - last_grow:.0f}s no growth) — restarting ffmpeg")
            try:
                self._start_audio(url, cache_path)
            except Exception as e:
                logger.error(f"Audio restart failed: {e}")
            last_size, last_grow = -1, time.monotonic()

    async def _signalr_stall_watchdog(self, signalr_client) -> None:
        try:
            await asyncio.sleep(_live_capture_num("signalrWatchdog.stallSeconds", 60))
        except asyncio.CancelledError:
            return
        while True:
            try:
                await asyncio.sleep(self._SIGNALR_CHECK_S)
            except asyncio.CancelledError:
                return
            if signalr_client is None or not signalr_client.is_alive:
                continue
            if not signalr_client.is_connected:
                continue
            age = signalr_client.last_message_age
            if age > _live_capture_num("signalrWatchdog.stallSeconds", 60):
                logger.warning(
                    f"SignalR data stalled ({age:.0f}s, no messages/Heartbeats) "
                    f"— forcing reconnect")
                signalr_client.force_reconnect()

    @staticmethod
    def _prune_empty_segment(cache_path: Path) -> None:
        current = cache_path / "commentary.aac"
        try:
            if not current.exists() or current.stat().st_size > 0:
                return
        except OSError:
            return
        for name in ("commentary.aac", "audio_info.json", "pdt_ledger.json"):
            p = cache_path / name
            try:
                if p.exists():
                    p.unlink()
            except OSError as e:
                logger.warning(f"Failed to prune empty audio sidecar {name}: {e}")
        logger.info(f"Pruned empty audio segment (0-byte commentary.aac) in {cache_path.name}")

    def _stop_audio(self, cache_path: Path) -> None:
        self._audio_url = None
        process, self._audio_process = self._audio_process, None

        if process is not None and process.poll() is None:
            try:
                process.send_signal(signal.SIGINT)
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.warning("ffmpeg did not exit on SIGINT, sending SIGKILL")
                try:
                    process.kill()
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    logger.error("ffmpeg did not die on SIGKILL — leaking process")
                except Exception as e:
                    logger.warning(f"Error force-killing ffmpeg: {e}")
            except Exception as e:
                logger.warning(f"Error stopping audio recording: {e}")

        gate, self._audio_gate = self._audio_gate, None
        if gate is not None:
            gate.join()
            if gate.onset_s is not None:
                self._sound_heard = True

        if self._pdt_tracker is not None:
            try:
                self._pdt_tracker.stop()
                self._pdt_tracker.join(timeout=3)
            except Exception as e:
                logger.warning(f"PdtTracker stop failed: {e}")
            self._pdt_tracker = None

        if gate is not None and gate.ended:
            self._audio_done = True
            self._mark_audio_end(cache_path, gate.end_s)

        if process is None:
            return

        audio_file = cache_path / "commentary.aac"
        if audio_file.exists():
            size_mb = audio_file.stat().st_size / (1024 * 1024)
            logger.info(f"Audio recording saved: {audio_file} ({size_mb:.1f} MB)")

        self._prune_empty_segment(cache_path)

    @staticmethod
    def _mark_audio_end(cache_path: Path, end_s: float) -> None:
        info_file = cache_path / "audio_info.json"
        try:
            info = json.loads(info_file.read_text())
            start = datetime.fromisoformat(info["start_utc"].replace("Z", "+00:00"))
            end = (start + timedelta(seconds=end_s)).replace(tzinfo=None)
            info["end_utc"] = end.isoformat(timespec="milliseconds") + "Z"
            info["ended"] = True
            info_file.write_text(json.dumps(info, indent=2))
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logger.warning(f"Failed to mark the end of audio: {e}")

    def get_status(self, session_id: str) -> dict:
        capture = self._captures.get(session_id)
        if not capture:
            raise ValueError(f"Capture not found: {session_id}")

        return {
            "session_id": session_id,
            "status": capture["status"].value,
            "message_count": capture["message_count"],
            "error": capture["error"],
        }


    def is_capturing_path(self, cache_path: Path) -> bool:
        target = Path(cache_path).resolve()
        for capture in self._captures.values():
            if capture["status"] not in (CaptureStatus.CONNECTING, CaptureStatus.CAPTURING):
                continue
            if Path(capture["cache_path"]).resolve() == target:
                return True
        return False

    @staticmethod
    def get_live_stream_position(
        cache_path: Path, rewind_bytes: Optional[int] = None
    ) -> tuple[int, Optional[str]]:
        if rewind_bytes is None:
            rewind_bytes = _live_capture_num("liveStreamRewindBytes", 64 * 1024)
        audio_file = cache_path / "commentary.aac"
        info_file = cache_path / "audio_info.json"
        if not audio_file.exists():
            return 0, None

        file_size = audio_file.stat().st_size
        if file_size == 0:
            return 0, None

        file_start_utc: Optional[datetime] = None
        if info_file.exists():
            try:
                info = json.loads(info_file.read_text())
                raw = info.get("start_utc")
                if raw:
                    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    file_start_utc = parsed.replace(tzinfo=None)
            except Exception:
                pass

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if file_start_utc is None:
            return max(0, file_size - rewind_bytes), now.isoformat() + "Z"

        elapsed = (now - file_start_utc).total_seconds()
        if elapsed <= 0:
            return 0, file_start_utc.isoformat() + "Z"

        byterate = file_size / elapsed
        seek_byte = max(0, file_size - rewind_bytes)
        if byterate > 0:
            seek_offset_sec = seek_byte / byterate
            effective_start = file_start_utc + timedelta(seconds=seek_offset_sec)
        else:
            effective_start = file_start_utc
        return seek_byte, effective_start.isoformat() + "Z"

    @staticmethod
    def _stop_weather_captures(cache_path) -> None:
        for weather_capture in (forecast_capture, radar_capture):
            try:
                if weather_capture.active_key == str(cache_path):
                    weather_capture.stop()
            except Exception:
                logger.exception("Weather capture stop failed for %s", cache_path)

    async def stop(self, session_id: str) -> None:
        capture = self._captures.get(session_id)
        if not capture:
            return

        if session_id in self._tasks:
            self._tasks[session_id].cancel()
            try:
                await self._tasks[session_id]
            except asyncio.CancelledError:
                pass
            del self._tasks[session_id]

        self._stop_weather_captures(capture.get("cache_path"))
        del self._captures[session_id]
        logger.info(f"Capture {session_id} stopped")


live_capture = LiveCaptureService()
