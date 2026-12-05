"""Publisher processor."""

import asyncio
import heapq
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import httpx

from app import lag_log, settings
from app.processing.processors.base import Processor

logger = logging.getLogger(__name__)

CLOCK_PRIORITY = -100
KEY_REJECTED_CLOSE = 4401
REDIRECT_STATUSES = (300, 301, 302, 303, 307, 308)
WS_LOGGER = logging.getLogger("websockets.client.publisher")
WS_LOGGER.setLevel(logging.INFO)
TRACK_TOPICS = ("trackSource", "trackSectors", "trackCorners", "trackCalibration")
RECONNECT_DELAY_S = 1.0
RECONNECT_MAX_S = 30.0
REPLAY_RETRIES = 5


def feed_url(base: str, session_name: str, live: bool) -> str:
    root = base.rstrip("/")
    if root.startswith("http"):
        root = "ws" + root[4:]
    return f"{root}/api/v1/publish/ws/{quote(session_name)}?mode=feed&live={'true' if live else 'false'}"


def auth_headers() -> dict | None:
    key = settings.get("ds.key", "")
    key = key.strip() if isinstance(key, str) else ""
    if not (key and settings.valid_access_key(key)):
        return None
    return {"Authorization": f"Bearer {key}"}


async def request_access_key(base: str) -> dict | None:
    """Request access key."""
    url = base.rstrip("/")
    if url.startswith("ws"):
        url = "http" + url[2:]
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(f"{url}/api/v1/publish/keys/request")
        response.raise_for_status()
        key = response.json()["key"]
        if not (isinstance(key, str) and key and settings.valid_access_key(key)):
            return None
        settings.save({"ds": {"key": key}})
    except Exception as e:
        logger.warning("PublisherProcessor: no access key from the publisher (%s)", type(e).__name__)
        return None
    return {"Authorization": f"Bearer {key}"}


class PublisherProcessor(Processor):
    def __init__(self, bus, session_type: str, session_path: Path):
        super().__init__(bus, session_type)
        self._session_path = Path(session_path)
        self._session_name = "_".join(self._session_path.parts[-3:])
        self._url = None
        self._headers = None
        self._rejected = False
        self._live = False
        self._start = None
        self._heap = []
        self._track: list = []
        self._now: datetime | None = None
        self._seq = 0
        self._ended = asyncio.Event()
        self._seen: set[int] = set()
        self._fresh = False
        self._task: asyncio.Task | None = None

    def subscribe(self) -> None:
        base = settings.get("ds.url", "")
        if not base:
            return
        from app.services.live_capture import live_capture
        self._live = live_capture.is_capturing_path(self._session_path)
        self._url = feed_url(base, self._session_name, self._live)
        self._headers = auth_headers()
        from app.processing.session import publisher_key_rejected
        publisher_key_rejected.discard(self._session_path)
        self._bus.on_clock(self._on_clock, priority=CLOCK_PRIORITY)
        self._task = asyncio.get_running_loop().create_task(self._run())

    def close(self) -> None:
        if self._task is not None:
            self._task.cancel()

    @property
    def pending_work(self) -> bool:
        return self._url is not None and not self._live and not self._ended.is_set()

    async def wait_pending(self) -> None:
        await self._ended.wait()

    def session_meta(self) -> dict:
        if self._url is None:
            return {}
        return {"publisher_key_rejected": "1" if self._rejected else "0"}

    def on_session_end(self, last_ts) -> None:
        self._now = self._now or last_ts
        self._apply_track()
        self._release(None)

    def _on_clock(self, clock_time: datetime) -> None:
        self._now = clock_time
        self._apply_track()
        self._release(clock_time)

    def _apply_track(self) -> None:
        while self._track and self._now is not None:
            topic, data = self._track.pop(0)
            try:
                self._bus.emit(topic, data, self._now)
            except Exception:
                logger.exception("PublisherProcessor: could not apply %s", topic)

    def _release(self, upto) -> None:
        while self._heap and (upto is None or self._heap[0][0] <= upto):
            ts, _, topic, data, offset_ms = heapq.heappop(self._heap)
            self._bus.emit(topic, data, ts)
            if lag_log.enabled():
                lag_log.record("emit", topic, ts, key=offset_ms,
                               ao=int((ts - self._bus.session_start).total_seconds() * 1000))

    def _on_frame(self, message: dict) -> None:
        topic = message["topic"]
        data = message.get("data")
        if topic == "state:hello":
            logger.info("PublisherProcessor: publisher clock %s (%s), session start %s",
                        data["publisher_now"], data["tz"], data["session_start"])
            if data["session_start"]:
                self._start = datetime.fromisoformat(data["session_start"])
        elif topic == "state:start":
            self._start = datetime.fromisoformat(data["session_start"])
        elif topic == "batch":
            for entry in data:
                mark = hash((entry["offset_ms"], entry["topic"], json.dumps(entry["data"], sort_keys=True)))
                if mark in self._seen:
                    continue
                self._seen.add(mark)
                self._fresh = True
                self._seq += 1
                if entry["topic"] in TRACK_TOPICS:
                    self._track.append((entry["topic"], entry["data"]))
                    continue
                ts = self._start + timedelta(milliseconds=entry["offset_ms"])
                heapq.heappush(self._heap, (ts, self._seq, entry["topic"], entry["data"], entry["offset_ms"]))
                if lag_log.enabled():
                    lag_log.record("recv", entry["topic"], ts, key=entry["offset_ms"])
            logger.info("PublisherProcessor: batch of %d entries, %d waiting for the clock", len(data), len(self._heap))
            self._apply_track()
        elif topic == "state:status" and data["finished"]:
            logger.info("PublisherProcessor: publisher says the session is complete, %d entries still waiting", len(self._heap))
            self._ended.set()

    async def _run(self) -> None:
        import websockets
        if self._headers is None and not settings.get("ds.key", ""):
            self._headers = await request_access_key(settings.get("ds.url", ""))
        failures = 0
        while True:
            self._fresh = False
            if await self._connect(websockets):
                return
            failures = 1 if self._fresh else failures + 1
            if not self._live and failures > REPLAY_RETRIES:
                logger.error("PublisherProcessor: publisher unreachable, %s continues without the publisher topics",
                             self._session_name)
                self._rejected = True
                self._ended.set()
                return
            await asyncio.sleep(min(RECONNECT_DELAY_S * 2 ** (failures - 1), RECONNECT_MAX_S))

    async def _connect(self, websockets) -> bool:
        """Connect."""
        logger.info("PublisherProcessor: connecting to %s", self._url)
        try:
            connection = websockets.connect(self._url, max_size=None, additional_headers=self._headers,
                                            logger=WS_LOGGER)
            connection.process_redirect = lambda exc: exc
            async with connection as ws:
                async for text in ws:
                    self._on_frame(json.loads(text))
        except Exception as exc:
            if (isinstance(exc, websockets.ConnectionClosed) and exc.rcvd is not None
                    and exc.rcvd.code == KEY_REJECTED_CLOSE):
                await self._on_key_rejected()
                return True
            if (isinstance(exc, websockets.InvalidStatus) and exc.response.status_code in REDIRECT_STATUSES
                    and "Location" in exc.response.headers):
                logger.error("PublisherProcessor: refused a redirect (HTTP %d), ds.url must be the publisher's "
                             "own address; %s continues without the publisher topics",
                             exc.response.status_code, self._session_name)
                self._rejected = True
                self._ended.set()
                return True
            logger.warning("PublisherProcessor: feed connection lost (%s), reconnecting", type(exc).__name__)
            return self._ended.is_set()
        if not self._ended.is_set():
            logger.warning("PublisherProcessor: feed closed before the session was complete, reconnecting")
            return False
        logger.info("PublisherProcessor: feed closed")
        return True

    async def _on_key_rejected(self) -> None:
        logger.error("PublisherProcessor: the publisher rejected the access key, or none is set (ds.key); "
                     "%s continues without the publisher topics", self._session_name)
        self._rejected = True
        self._ended.set()
        from app.processing.session import session_manager
        await session_manager.report_key_rejected(self._session_path)
