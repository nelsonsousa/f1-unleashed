"""Signalr client."""

import asyncio
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import requests
from signalrcore.hub_connection_builder import HubConnectionBuilder
from signalrcore.messages.completion_message import CompletionMessage
from signalrcore.messages.message_type import MessageType

from app import settings
from app.log_levels import VERBOSE
from app.services.livetiming_fetcher import get_topics_for_session

logger = logging.getLogger(__name__)

STEP_REPLY_WAIT_S = 10
HEARTBEAT_CHECK_S = 15
HEARTBEAT_TIMEOUT_S = 45
GATE_INITIAL_TOPICS = ["ArchiveStatus"]
LIVE_TOPIC_ORDER = [
    "ArchiveStatus", "ExtrapolatedClock", "SessionInfo", "SessionStatus", "SessionData", "TrackStatus",
    "RaceControlMessages", "TlaRcm", "DriverList", "TimingAppData", "TimingData", "TimingDataF1",
    "TimingStats", "DriverRaceInfo", "DriverTracker", "OvertakeSeries", "PitStop", "PitStopSeries",
    "PitLaneTimeCollection", "LapCount", "LapSeries", "TopThree", "ChampionshipPrediction",
    "CurrentTyres", "TyreStintSeries", "AudioStreams", "ContentStreams", "TeamRadio", "WeatherData",
    "WeatherDataSeries", "CarData.z", "Position.z", "Heartbeat",
]


def _holds_capture_data(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    return True
                if not isinstance(record, dict) or record.get("Type") != "_SessionEnd":
                    return True
    except OSError:
        return False
    return False


def _signalr_negotiate_url() -> str:
    base = settings.get("endpoints.f1LivetimingBase", "https://livetiming.formula1.com")
    negotiate_path = settings.get("signalr.negotiatePath", "/signalrcore/negotiate")
    return f"{base}{negotiate_path}"


def _signalr_connection_url() -> str:
    base = settings.get("endpoints.f1LivetimingBase", "https://livetiming.formula1.com")
    ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
    connection_path = settings.get("signalr.connectionPath", "/signalrcore")
    return f"{ws_base}{connection_path}"

def _live_subscribe_topics() -> list[str]:
    catalog = get_topics_for_session(is_race=True)
    return LIVE_TOPIC_ORDER + [t for t in catalog if t not in LIVE_TOPIC_ORDER]


class F1SignalRClient:
    def __init__(
        self,
        cache_path: Optional[Path],
        timeout: Optional[int] = None,
        reconnect_base: Optional[float] = None,
        reconnect_max: Optional[float] = None,
        max_reconnect_attempts: Optional[int] = None,
        is_race: Optional[bool] = None,
        scheduled_window: Optional[tuple] = None,
        keep_alive: bool = False,
    ):
        self._keep_alive = keep_alive
        self.on_change = None
        self.archive_status: Optional[str] = None
        self.session_info: Optional[dict] = None
        self._gate: Optional[str] = None
        self._step: Optional[str] = None
        self._step_started = 0.0
        self._step_reply = None
        self._step_failed = False
        self._hb_last = 0.0
        self._hb_check_at = 0.0
        self.cache_path = Path(cache_path) if cache_path is not None else None
        if self.cache_path is not None:
            self.cache_path.mkdir(parents=True, exist_ok=True)

        self._timeout = (
            timeout if timeout is not None
            else int(settings.get("signalr.timeoutSeconds", 120))
        )
        self._reconnect_base = (
            reconnect_base if reconnect_base is not None
            else float(settings.get("signalr.reconnectBaseSeconds", 5.0))
        )
        self._reconnect_max = (
            reconnect_max if reconnect_max is not None
            else float(settings.get("signalr.reconnectMaxSeconds", 60.0))
        )
        self._max_reconnect_attempts = (
            max_reconnect_attempts if max_reconnect_attempts is not None
            else int(settings.get("signalr.maxReconnectAttempts", 0))
        )
        self._is_race = is_race if is_race is not None else True

        self._connection: Optional[Any] = None
        self._is_connected = False
        self._is_running = False
        self._force_reconnect = False
        self._thread: Optional[threading.Thread] = None

        self._output_file = None
        self._session_start: Optional[datetime] = None
        self._t_last_message: float = 0
        self._message_count = 0
        self._session_ended_cleanly = False
        self._seen_topics: set = set()
        self._topic_counts: dict = {}
        self._topic_counts_since: float | None = None

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._message_queue: Optional[asyncio.Queue] = None

    def _get_auth_token(self) -> Optional[str]:
        """Get auth token."""
        from app.services.auth_service import auth_service
        token = auth_service._load_token()
        if token:
            logger.info("Using F1 auth token for SignalR connection")
        else:
            logger.warning("No F1 auth token found - CarData.z and Position.z will not be available")
        return token

    def _on_message(self, msg: list | CompletionMessage):
        """On message."""
        self._t_last_message = time.time()
        timestamp = datetime.now(timezone.utc).replace(tzinfo=None)

        if self._session_start is None:
            self._session_start = timestamp

        try:
            if isinstance(msg, CompletionMessage):
                for key, value in msg.result.items():
                    self._process_message(key, value, timestamp)

            elif isinstance(msg, list):
                if len(msg) >= 2:
                    topic = msg[0]
                    data = msg[1]

                    if isinstance(data, str):
                        try:
                            data = json.loads(data)
                        except json.JSONDecodeError:
                            pass

                    self._process_message(topic, data, timestamp)

            else:
                logger.warning(f"Unknown message type: {type(msg)}")

        except Exception as e:
            logger.error(f"Error processing message: {e}")

    def _process_message(self, topic: str, data: Any, timestamp: datetime):
        """Process message."""
        if topic == "ArchiveStatus" and isinstance(data, dict):
            status = data.get("Status")
            if status == "Complete":
                self._session_ended_cleanly = True
            elif status == "Generating":
                self._session_ended_cleanly = False

        offset = timestamp - self._session_start if self._session_start else timedelta(0)

        message = {
            "Type": topic,
            "Json": data,
            "DateTime": timestamp.isoformat(),
        }

        if self._output_file:
            try:
                self._output_file.write(json.dumps(message) + "\n")
                self._output_file.flush()
            except Exception as e:
                logger.error(f"Error writing to cache: {e}")

        self._message_count += 1
        if logger.isEnabledFor(VERBOSE):
            self._note_topic(str(topic))

        if self._message_queue and self._loop:
            try:
                self._loop.call_soon_threadsafe(
                    self._message_queue.put_nowait,
                    {
                        "type": "timing",
                        "topic": topic,
                        "data": data,
                        "timestamp": timestamp.isoformat(),
                        "offset": offset.total_seconds(),
                    }
                )
            except Exception as e:
                logger.warning(f"Failed to queue message: {e}")

    def _note_topic(self, topic: str) -> None:
        if topic not in self._seen_topics:
            self._seen_topics.add(topic)
            logger.log(VERBOSE, "SignalR first message on topic %s", topic)
        if not logger.isEnabledFor(logging.DEBUG):
            return
        now = time.monotonic()
        if self._topic_counts_since is None:
            self._topic_counts_since = now
        self._topic_counts[topic] = self._topic_counts.get(topic, 0) + 1
        elapsed = now - self._topic_counts_since
        if elapsed >= 10.0:
            logger.debug("SignalR messages per topic in the last %.0f s: %s", elapsed,
                         ", ".join(f"{k}={v}" for k, v in sorted(self._topic_counts.items())))
            self._topic_counts = {}
            self._topic_counts_since = now

    def _queue_status(self, status: str) -> None:
        """Queue status."""
        if self._message_queue and self._loop:
            self._loop.call_soon_threadsafe(
                self._message_queue.put_nowait,
                {"type": "status", "status": status}
            )

    def _on_connect(self):
        """On connect."""
        self._is_connected = True
        logger.info("SignalR connection established")
        self._queue_status("connected")

    def _on_close(self):
        """On close."""
        self._is_connected = False
        logger.info("SignalR connection closed")

    def _watch_for_close_frame(self, connection) -> None:
        transport = getattr(connection, "transport", None)
        inner = getattr(transport, "_on_message", None)
        if not callable(inner):
            return

        def wrapped(messages):
            try:
                if any(getattr(m, "type", None) == MessageType.close for m in messages):
                    logger.warning("SignalR Close frame received from server")
                    self._is_connected = False
            except Exception as e:
                logger.error(f"Error inspecting SignalR frames: {e}")
            return inner(messages)

        transport._on_message = wrapped

    def _on_error(self, error):
        """On error."""
        logger.error(f"SignalR connection error: {error}")

        if self._message_queue and self._loop:
            self._loop.call_soon_threadsafe(
                self._message_queue.put_nowait,
                {"type": "error", "message": str(error)}
            )

    def _run_connection(self):
        """Run connection."""
        if self.cache_path is not None:
            live_file = self.cache_path / "live.jsonl"
            mode = "a" if _holds_capture_data(live_file) else "w"
            self._output_file = open(live_file, mode, encoding="utf-8")

        consecutive_failures = 0
        try:
            while self._is_running:
                count_before = self._message_count
                try:
                    reason = self._connect_and_serve()
                except Exception as e:
                    logger.error(f"SignalR connection error: {e}")
                    reason = "error"
                self._teardown_connection()

                if self._message_count > count_before:
                    consecutive_failures = 0

                if not self._is_running or reason in ("stopped", "idle"):
                    logger.log(VERBOSE, "SignalR not reconnecting (reason=%s)", reason)
                    break

                if self._session_ended_cleanly:
                    logger.info(
                        "SignalR session ended cleanly (ArchiveStatus Complete observed); "
                        f"not reconnecting (reason={reason})"
                    )
                    break

                consecutive_failures += 1
                if 0 < self._max_reconnect_attempts < consecutive_failures:
                    logger.error(
                        "SignalR reconnect attempts exhausted "
                        f"({consecutive_failures}); ending capture"
                    )
                    break
                delay = min(self._reconnect_base * consecutive_failures,
                            self._reconnect_max)
                logger.warning(
                    f"SignalR connection lost ({reason}); reconnecting in "
                    f"{delay:.0f}s (attempt {consecutive_failures})"
                )
                self._queue_status("reconnecting")
                slept = 0.0
                while slept < delay and self._is_running:
                    time.sleep(0.5)
                    slept += 0.5
        finally:
            self._finalize_capture()

    def _connect_and_serve(self) -> str:
        headers = {}
        try:
            logger.info("Pre-negotiating SignalR connection...")
            r = requests.options(_signalr_negotiate_url(), headers=headers, timeout=30)
            if "AWSALBCORS" in r.cookies:
                headers["Cookie"] = f"AWSALBCORS={r.cookies['AWSALBCORS']}"
                logger.info("Got AWSALBCORS cookie")
        except Exception as e:
            logger.warning(f"Pre-negotiate failed: {e}")

        options = {
            "verify_ssl": True,
            "headers": headers,
        }
        if self._get_auth_token() is not None:
            options["access_token_factory"] = self._get_auth_token

        logger.info("Building SignalR connection...")
        self._connection = HubConnectionBuilder() \
            .with_url(_signalr_connection_url(), options=options) \
            .configure_logging(logging.WARNING) \
            .build()

        self._connection.on_open(self._on_connect)
        self._connection.on_close(self._on_close)
        self._connection.on_error(self._on_error)
        self._connection.on("feed", self._on_feed)
        self._watch_for_close_frame(self._connection)

        logger.info("Starting SignalR connection...")
        self._connection.start()

        timeout_count = 0
        while not self._is_connected and timeout_count < 100 and self._is_running:
            time.sleep(0.1)
            timeout_count += 1

        if not self._is_connected:
            logger.warning("Failed to establish SignalR connection")
            return "error"

        self._begin_gated()

        self._t_last_message = time.time()

        self._force_reconnect = False
        while self._is_running and self._is_connected:
            time.sleep(1)
            self._serve_tick()
            if self._force_reconnect:
                self._force_reconnect = False
                logger.warning("SignalR force-reconnect requested (data stall) — dropping")
                return "dropped"
            if self._timeout > 0 and time.time() - self._t_last_message > self._timeout:
                logger.warning(f"No data for {self._timeout}s, disconnecting...")
                return "idle"

        return "stopped" if not self._is_running else "dropped"

    @property
    def session_live(self) -> bool:
        return self.archive_status == "Generating"

    @property
    def _is_probe(self) -> bool:
        return self.cache_path is None

    def _ingest(self, topic, data):
        timestamp = datetime.now(timezone.utc).replace(tzinfo=None)
        if self._session_start is None:
            self._session_start = timestamp
        self._process_message(topic, data, timestamp)

    def _fail(self, why):
        logger.warning(f"{why}; reconnecting")
        self._force_reconnect = True

    def _begin_gated(self):
        self._gate = None
        self._step = "wait_archive" if self._is_probe else "wait_all"
        self._step_started = time.time()
        self._step_reply = None
        self._step_failed = False
        self._hb_last = time.time()
        self._hb_check_at = time.time() + HEARTBEAT_CHECK_S
        if self._is_probe:
            logger.info(f"Subscribing to {GATE_INITIAL_TOPICS} to learn whether a session is live...")
            topics = list(GATE_INITIAL_TOPICS)
        else:
            topics = _live_subscribe_topics()
            logger.info(f"Subscribing to all {len(topics)} topics...")
        self._connection.send("Subscribe", [topics], on_invocation=self._on_step_reply)

    def _on_step_reply(self, msg):
        self._step_reply = msg

    def _reply_result(self, msg):
        error = getattr(msg, "error", None)
        if error:
            self._fail(f"Subscription error: {error}")
            return None
        result = getattr(msg, "result", None)
        return result if isinstance(result, dict) else {}

    @staticmethod
    def _status_of(data):
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                return None, None
        if isinstance(data, dict) and data.get("Status") in ("Generating", "Complete"):
            return data["Status"], data
        return None, None

    def _notify(self):
        if self.on_change is not None and self._loop is not None:
            self._loop.call_soon_threadsafe(self.on_change)

    def _apply_archive_status(self, status, data):
        previous = self.archive_status
        self.archive_status = status
        if not self._is_probe:
            self._ingest("ArchiveStatus", dict(data))
        if status != previous:
            logger.info(f"ArchiveStatus {previous} -> {status}")
            self._notify()
        if status == "Complete":
            if self._is_probe and not self._keep_alive:
                self._is_running = False
            self._gate = None
            self._step = None

    def _handle_archive_reply(self, msg):
        result = self._reply_result(msg)
        if result is None:
            self._step = None
            return
        status, data = self._status_of(result.get("ArchiveStatus"))
        if status is None:
            self._step = None
            self._fail(f"ArchiveStatus reply not understood: {result.get('ArchiveStatus')!r}")
            return
        self._step = None
        self._apply_archive_status(status, data)

    def _handle_all_reply(self, msg):
        result = self._reply_result(msg)
        self._step = None
        if result is None:
            return
        status, _ = self._status_of(result.get("ArchiveStatus"))
        if status is not None:
            previous, self.archive_status = self.archive_status, status
            if status != previous:
                logger.info(f"ArchiveStatus {previous} -> {status}")
                self._notify()
        self._on_message(msg)
        self._gate = "new"
        self._hb_last = time.time()
        logger.info(f"Subscribed to all topics: {sorted(result.keys())}")

    def _on_feed(self, msg):
        topic = msg[0] if isinstance(msg, list) and msg else None
        if topic == "ArchiveStatus" and len(msg) >= 2:
            status, data = self._status_of(msg[1])
            if status is not None:
                self._apply_archive_status(status, data)
            return
        if topic == "Heartbeat":
            self._hb_last = time.time()
        if self._gate == "new":
            self._on_message(msg)

    def _send_step(self, method, topics, next_step):
        self._step_reply = None
        self._step_started = time.time()
        self._step = next_step
        self._connection.send(method, [topics], on_invocation=self._on_step_reply)

    def _serve_tick(self):
        now = time.time()
        step = self._step
        if step in ("wait_archive", "wait_all"):
            if self._step_reply is None:
                if now - self._step_started > STEP_REPLY_WAIT_S:
                    self._step = None
                    self._fail(f"No reply to the {step} request within {STEP_REPLY_WAIT_S}s")
                return
            msg, self._step_reply = self._step_reply, None
            if step == "wait_archive":
                self._handle_archive_reply(msg)
            else:
                self._handle_all_reply(msg)
            return
        if self._gate == "new" and now >= self._hb_check_at:
            self._hb_check_at = now + HEARTBEAT_CHECK_S
            quiet = now - self._hb_last
            if quiet > HEARTBEAT_TIMEOUT_S:
                self._fail(f"No Heartbeat for {int(quiet)}s (limit {HEARTBEAT_TIMEOUT_S}s)")

    def _teardown_connection(self):
        if self._connection:
            try:
                self._connection.stop()
            except Exception:
                pass
            self._connection = None
        self._is_connected = False

    def _finalize_capture(self):
        """Finalize capture."""
        if self._output_file:
            try:
                end_marker = {
                    "Type": "_SessionEnd",
                    "DateTime": datetime.now(timezone.utc).replace(tzinfo=None).isoformat(),
                    "Json": {"MessageCount": self._message_count},
                }
                self._output_file.write(json.dumps(end_marker) + "\n")
                self._output_file.flush()
            except Exception as e:
                logger.warning(f"Failed to write end marker: {e}")
            try:
                self._output_file.close()
            except Exception:
                pass
            self._output_file = None

        self._is_connected = False
        self._queue_status("disconnected")
        logger.info(f"SignalR client stopped. Received {self._message_count} messages.")

    def start(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> asyncio.Queue:
        if self._is_running:
            raise RuntimeError("Client is already running")

        self._is_running = True
        self._loop = loop or asyncio.get_event_loop()
        self._message_queue = None if self._is_probe else asyncio.Queue()

        self._thread = threading.Thread(target=self._run_connection, daemon=True)
        self._thread.start()

        return self._message_queue

    def stop(self):
        """Stop."""
        self._is_running = False

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)

    @property
    def is_connected(self) -> bool:
        return self._is_connected

    @property
    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @property
    def last_message_age(self) -> float:
        return time.time() - self._t_last_message

    def force_reconnect(self) -> None:
        self._force_reconnect = True

    @property
    def message_count(self) -> int:
        """Message count."""
        return self._message_count
