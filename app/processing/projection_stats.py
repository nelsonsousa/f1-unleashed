import atexit
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from app import settings as settings_store
from app.processing.projection_kernel.stats import Stats

logger = logging.getLogger("app.processing.projection_stats")

STATS_ENV = "APP_PROJECTION_STATS"
METRICS_DIR_NAME = "metrics"
FILE_PREFIX = "projection-"
FILE_SUFFIX = ".jsonl"

_stats = None


def enabled() -> bool:
    return os.environ.get(STATS_ENV, "1").strip().lower() not in ("0", "false", "off", "no")


def metrics_dir() -> Path:
    return Path(settings_store.DATA_HOME) / METRICS_DIR_NAME


def _log_sink(stats):
    def sink(row):
        logger.info(stats.format(row))
    return sink


def _file_sink(row):
    now = datetime.now(timezone.utc)
    record = {"ts": now.isoformat(), "pid": os.getpid(), **row}
    try:
        d = metrics_dir()
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{FILE_PREFIX}{now:%Y-%m-%d}{FILE_SUFFIX}", "a", encoding="utf-8") as f:
            f.write(json.dumps(record, separators=(",", ":")) + "\n")
    except OSError:
        logger.warning("projection stats could not be written to %s", metrics_dir(), exc_info=True)


def get():
    global _stats
    if not enabled():
        return None
    if _stats is None:
        _stats = Stats()
        _stats.sinks = [_log_sink(_stats), _file_sink]
        atexit.register(report_final)
    return _stats


def report_final() -> None:
    if _stats is not None:
        _stats.report(True)


def reset() -> None:
    global _stats
    _stats = None
