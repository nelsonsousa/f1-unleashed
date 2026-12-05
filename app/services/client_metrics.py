"""Client metrics."""

import json
import logging
import queue
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, StrictInt, field_validator

from app import settings as settings_store

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_BODY_BYTES = 8192
RETENTION_DAYS = 14
CAP_BYTES = 50 * 1024 * 1024
METRICS_DIR_NAME = "metrics"
FILE_PREFIX = "client-"
FILE_SUFFIX = ".jsonl"
FILE_RE = re.compile(r"^client-(\d{4}-\d{2}-\d{2})\.jsonl$")

PAGE_BURST = 10
PAGE_REFILL_PER_MINUTE = 6
GLOBAL_PER_MINUTE = 60
LIMITER_MAX_PAGES = 256
WRITE_QUEUE_MAX = 1024
WARN_INTERVAL_SECONDS = 60.0

MAX_COUNT = 10 ** 9
MAX_MS = 24 * 3600 * 1000
MAX_HEAP_BYTES = 2 ** 44

SUMMARY_DEFAULT_DAYS = RETENTION_DAYS
P95_LONG_TASK_MAX_MS = 250
P95_FRAME_MAX_MS = 100
P95_SEEK_MAX_MS = 2000
P95_QUEUE_AGE_MAX_MS = 1000

Count = Annotated[StrictInt, Field(ge=0, le=MAX_COUNT)]
Ms = Annotated[Union[StrictInt, StrictFloat], Field(ge=0, le=MAX_MS, allow_inf_nan=False)]
Ratio = Annotated[Union[StrictInt, StrictFloat], Field(ge=0, le=1, allow_inf_nan=False)]
Buckets = Annotated[list[Count], Field(min_length=5, max_length=5)]
Label = Annotated[str, Field(min_length=1, max_length=64)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserAgent(_Strict):
    family: Label
    major: Annotated[StrictInt, Field(ge=0, le=100000)]


class LongTasks(_Strict):
    count: Count
    totalMs: Ms
    maxMs: Ms
    over100: Count
    over250: Count


class Frames(_Strict):
    count: Count
    maxMs: Ms
    buckets: Buckets


class Slowest(_Strict):
    id: Label
    ms: Ms


class Flush(_Strict):
    count: Count
    maxMs: Ms
    buckets: Buckets
    slowest: Optional[Annotated[list[Slowest], Field(max_length=3)]] = None


class Bus(_Strict):
    messages: Count
    maxHandlerMs: Ms
    maxQueueAgeMs: Ms
    buckets: Buckets


class Seek(_Strict):
    count: Count
    maxMs: Ms
    lastMs: Ms


class InputDelay(_Strict):
    maxMs: Ms
    over200: Count


class Reconnects(_Strict):
    count: Count
    disconnectedMs: Ms


class ClientRecord(_Strict):
    v: Literal[1]
    pageId: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")]
    page: Annotated[str, Field(min_length=1, max_length=128, pattern=r"^/[A-Za-z0-9._~/%-]*$")]
    mode: Literal["live", "replay"]
    sessionType: Literal["practice", "qualifying", "race"]
    speed: Literal[1, 2, 4]
    ua: UserAgent
    windowMs: Ms
    hiddenRatio: Ratio
    restoringRatio: Ratio
    breach: StrictBool
    frames: Frames
    flush: Flush
    bus: Bus
    reconnects: Reconnects
    longTasks: Optional[LongTasks] = None
    inputDelay: Optional[InputDelay] = None
    seek: Optional[Seek] = None
    heapBytes: Optional[Annotated[StrictInt, Field(ge=0, le=MAX_HEAP_BYTES)]] = None

    @field_validator("speed", mode="before")
    @classmethod
    def _speed_not_bool(cls, value):
        if isinstance(value, bool):
            raise ValueError("speed must be a number")
        return value

    @field_validator("page")
    @classmethod
    def _no_double_slash(cls, value: str) -> str:
        if "//" in value:
            raise ValueError("page must be a plain path")
        return value


def parse_json_object(raw: bytes) -> object:
    def refuse(token: str):
        raise ValueError(f"non-finite number {token}")
    return json.loads(raw.decode("utf-8"), parse_constant=refuse)


def beacon_enabled() -> bool:
    return settings_store.get("metrics.clientBeacon", True) is not False


class RateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pages: dict[str, tuple[float, float]] = {}
        self._global: deque = deque()

    def allow(self, page_id: str) -> bool:
        now = time.monotonic()
        rate = PAGE_REFILL_PER_MINUTE / 60.0
        with self._lock:
            while self._global and now - self._global[0] >= 60.0:
                self._global.popleft()
            if len(self._global) >= GLOBAL_PER_MINUTE:
                return False
            tokens, stamp = self._pages.get(page_id, (float(PAGE_BURST), now))
            tokens = min(float(PAGE_BURST), tokens + (now - stamp) * rate)
            if tokens < 1.0:
                self._pages[page_id] = (tokens, now)
                return False
            if page_id not in self._pages and len(self._pages) >= LIMITER_MAX_PAGES:
                self._evict(now, rate)
            self._pages[page_id] = (tokens - 1.0, now)
            self._global.append(now)
            return True

    def _evict(self, now: float, rate: float) -> None:
        for key in [k for k, (t, s) in self._pages.items() if t + (now - s) * rate >= PAGE_BURST]:
            del self._pages[key]
        while len(self._pages) >= LIMITER_MAX_PAGES:
            del self._pages[next(iter(self._pages))]


limiter = RateLimiter()


def metrics_dir() -> Path:
    return Path(settings_store.DATA_HOME) / METRICS_DIR_NAME


def day_file_name(moment: datetime) -> str:
    return f"{FILE_PREFIX}{moment.astimezone(timezone.utc).date().isoformat()}{FILE_SUFFIX}"


def instance_name() -> str:
    return Path(settings_store.DATA_HOME).name or "default"


def build_line(record: ClientRecord, moment: datetime) -> str:
    data = record.model_dump(exclude_none=True)
    data["instance"] = instance_name()
    data["receivedAt"] = moment.astimezone(timezone.utc).isoformat(timespec="milliseconds")
    return json.dumps(data, separators=(",", ":"), allow_nan=False)


class _Writer:
    def __init__(self) -> None:
        self._queue: queue.Queue = queue.Queue(maxsize=WRITE_QUEUE_MAX)
        self._thread: Optional[threading.Thread] = None
        self._start_lock = threading.Lock()
        self._last_warn = float("-inf")
        self.dropped = 0

    def submit(self, directory: Path, name: str, line: str) -> bool:
        self._ensure_thread()
        try:
            self._queue.put_nowait((directory, name, line))
            return True
        except queue.Full:
            self._warn("client metrics write queue full, record dropped")
            return False

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._start_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="client-metrics-writer", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while True:
            directory, name, line = self._queue.get()
            try:
                directory.mkdir(parents=True, exist_ok=True)
                if at_cap(directory, name):
                    self.dropped += 1
                    self._warn("client metrics storage is at the size cap, record dropped")
                    continue
                with open(directory / name, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
                prune(directory, name)
            except Exception as e:
                self._warn(f"client metrics write failed: {type(e).__name__}: {e}")

    def _warn(self, message: str) -> None:
        now = time.monotonic()
        if now - self._last_warn >= WARN_INTERVAL_SECONDS:
            self._last_warn = now
            logger.warning(message)


writer = _Writer()


def prune(directory: Path, current_name: str) -> None:
    files = []
    for p in directory.iterdir():
        m = FILE_RE.match(p.name)
        if m and p.is_file():
            files.append((m.group(1), p))
    files.sort(key=lambda t: t[0])
    if len(files) > RETENTION_DAYS:
        for _, p in files[:-RETENTION_DAYS]:
            if p.name != current_name:
                _unlink(p)
        files = files[-RETENTION_DAYS:]
    sizes = {}
    for _, p in files:
        try:
            sizes[p] = p.stat().st_size
        except OSError:
            sizes[p] = 0
    total = sum(sizes.values())
    for _, p in files:
        if total <= CAP_BYTES:
            break
        if p.name == current_name:
            continue
        _unlink(p)
        total -= sizes[p]


def at_cap(directory: Path, current_name: str) -> bool:
    if total_bytes(directory) < CAP_BYTES:
        return False
    prune(directory, current_name)
    return total_bytes(directory) >= CAP_BYTES


def total_bytes(directory: Path) -> int:
    total = 0
    for p in directory.iterdir():
        if FILE_RE.match(p.name):
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError as e:
        logger.warning("client metrics prune could not remove %s: %s", path.name, e)


def store(record: ClientRecord) -> bool:
    moment = datetime.now(timezone.utc)
    return writer.submit(metrics_dir(), day_file_name(moment), build_line(record, moment))
