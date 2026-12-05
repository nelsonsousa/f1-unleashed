import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from app import settings as settings_store

logger = logging.getLogger("app.processing.handler_profile")

STATS_ENV = "APP_PROCESSOR_STATS"
FILE_PREFIX = "processors-"
FILE_SUFFIX = ".jsonl"
TOP_CLASSES = 14
TOP_METHODS = 10


def enabled() -> bool:
    return os.environ.get(STATS_ENV, "1").strip().lower() not in ("0", "false", "off", "no")


def _key(handler) -> str:
    owner = getattr(handler, "__self__", None)
    name = getattr(handler, "__name__", None) or getattr(handler, "__qualname__", None)
    if name is None:
        name = type(handler).__name__
    if owner is not None:
        return f"{type(owner).__name__}.{name}"
    qual = getattr(handler, "__qualname__", name)
    return qual.replace("<locals>.", "")


class HandlerProfile:
    def __init__(self, clock=time.thread_time_ns):
        self._clock = clock
        self._ns = {}
        self._calls = {}
        self._child = 0
        self._keys = {}

    def key_for(self, handler) -> str:
        k = self._keys.get(id(handler))
        if k is None:
            k = self._keys[id(handler)] = _key(handler)
        return k

    def call(self, key, fn, *args):
        clock = self._clock
        saved = self._child
        self._child = 0
        t0 = clock()
        try:
            fn(*args)
        finally:
            elapsed = clock() - t0
            own = elapsed - self._child
            self._ns[key] = self._ns.get(key, 0) + own
            self._calls[key] = self._calls.get(key, 0) + 1
            self._child = saved + elapsed

    def rows(self):
        return [(k, self._ns[k], self._calls[k]) for k in self._ns]

    def by_class(self):
        agg = {}
        for k, ns, calls in self.rows():
            cls = k.split(".", 1)[0] if "." in k else k
            a = agg.setdefault(cls, [0, 0])
            a[0] += ns
            a[1] += calls
        return agg


def metrics_dir() -> Path:
    return Path(settings_store.DATA_HOME) / "metrics"


def report(profile: HandlerProfile, session: str, messages: int, session_cpu_s: float) -> None:
    if profile is None:
        return
    handlers_s = sum(ns for _, ns, _ in profile.rows()) / 1e9
    other_s = max(session_cpu_s - handlers_s, 0.0)
    classes = sorted(profile.by_class().items(), key=lambda kv: -kv[1][0])
    methods = sorted(profile.rows(), key=lambda r: -r[1])
    pct = (lambda s: (100.0 * s / session_cpu_s) if session_cpu_s > 0 else 0.0)
    lines = [
        f"processor stats {session}: session_cpu={session_cpu_s:.1f}s messages={messages} "
        f"handlers={handlers_s:.1f}s ({pct(handlers_s):.0f}%) outside_handlers={other_s:.1f}s ({pct(other_s):.0f}%)"
    ]
    for cls, (ns, calls) in classes[:TOP_CLASSES]:
        s = ns / 1e9
        lines.append(f"  {cls}: {s:.1f}s ({pct(s):.1f}%) calls={calls}")
    lines.append("  top handlers:")
    for k, ns, calls in methods[:TOP_METHODS]:
        s = ns / 1e9
        lines.append(f"    {k}: {s:.1f}s ({pct(s):.1f}%) calls={calls} mean={ns / calls / 1000:.1f}us")
    logger.info("\n".join(lines))
    now = datetime.now(timezone.utc)
    record = {
        "ts": now.isoformat(),
        "pid": os.getpid(),
        "session": session,
        "messages": messages,
        "session_cpu_s": session_cpu_s,
        "handlers_cpu_s": handlers_s,
        "outside_handlers_cpu_s": other_s,
        "handlers": {k: {"cpu_s": ns / 1e9, "calls": calls} for k, ns, calls in methods},
    }
    try:
        d = metrics_dir()
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{FILE_PREFIX}{now:%Y-%m-%d}{FILE_SUFFIX}", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")
    except OSError:
        logger.warning("processor stats could not be written to %s", metrics_dir(), exc_info=True)
