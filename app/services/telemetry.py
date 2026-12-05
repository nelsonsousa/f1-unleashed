"""Telemetry."""
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

from app import config, settings

logger = logging.getLogger(__name__)

TELEMETRY_DIR = config.DATA_DIR / "telemetry"


def enabled() -> bool:
    return bool(settings.get("telemetry", False))


def _safe(name: str) -> str:
    """Safe."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name or "unknown")


def record(session: str, kind: str, event: dict) -> None:
    if not enabled():
        return
    try:
        TELEMETRY_DIR.mkdir(parents=True, exist_ok=True)
        rec = {"t": int(time.time() * 1000), "kind": kind}
        rec.update(event or {})
        with open(TELEMETRY_DIR / f"{_safe(session)}.server.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError as e:
        logger.debug("telemetry write failed: %s", e)


def save_client_timeline(session: str, payload: Any) -> Path:
    TELEMETRY_DIR.mkdir(parents=True, exist_ok=True)
    path = TELEMETRY_DIR / f"{_safe(session)}.client.{int(time.time() * 1000)}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    return path
