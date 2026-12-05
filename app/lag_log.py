"""Lag log."""

import json
import os
import threading
import time
from datetime import datetime

PATH = os.environ.get("F1U_LAG_LOG", "")
COMPONENT = os.environ.get("F1U_LAG_COMPONENT", "")
SAMPLED_PREFIXES = ("liveTelemetry:", "livePosition:")
PUBLISHED_PREFIXES = ("driverDelta:", "lapPrediction:", "trackCalibration")
SAMPLE_MOD = 10

_lock = threading.Lock()
_file = None


def enabled() -> bool:
    return bool(PATH)


def tracked(topic: str, offset_ms: int) -> bool:
    if topic.startswith(PUBLISHED_PREFIXES):
        return True
    return topic.startswith(SAMPLED_PREFIXES) and offset_ms % SAMPLE_MOD == 0


def epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def record(stage: str, topic: str, ts: datetime | None, key=None, ao=None) -> None:
    global _file
    line = json.dumps({"c": COMPONENT, "s": stage, "t": topic, "ts": epoch_ms(ts) if ts else None,
                       "k": key, "ao": ao, "w": int(time.time() * 1000)})
    with _lock:
        if _file is None:
            _file = open(PATH, "a", buffering=1)
        _file.write(line + "\n")
