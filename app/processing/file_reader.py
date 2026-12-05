"""File reader."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Optional

logger = logging.getLogger(__name__)

SESSION_END_MARKER = "_SessionEnd"
SESSION_INFO_SCAN_LIMIT_BYTES = 1024 * 1024


@dataclass
class RawLine:
    topic: str
    data: Any
    envelope_ts: datetime


def _parse_timestamp(dt_str: str) -> Optional[datetime]:
    """Parse timestamp."""
    try:
        dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, AttributeError):
        return None


def parse_scheduled_start_utc(session_info: dict) -> Optional[datetime]:
    """Parse scheduled start utc."""
    if not isinstance(session_info, dict):
        return None
    sd = session_info.get("StartDate")
    off = session_info.get("GmtOffset")
    if not sd or not off or not isinstance(off, str):
        return None
    try:
        start_local = datetime.fromisoformat(sd).replace(tzinfo=None)
        off = off.strip()
        sign = -1 if off.startswith("-") else 1
        h, m, s = (off.lstrip("+-").split(":") + ["0", "0", "0"])[:3]
        offset = sign * timedelta(hours=int(h), minutes=int(m), seconds=int(float(s)))
        return (start_local - offset).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


async def read_jsonl(
    session_path: Path,
    *,
    fast: bool = False,
    tail_follow: bool = False,
    poll_interval: float = 0.5,
    on_caught_up: Optional[Callable] = None,
    stop_follow: Optional[asyncio.Event] = None,
) -> AsyncIterator[RawLine]:
    """Read jsonl."""
    live_file = session_path / "live.jsonl"
    if not live_file.exists():
        raise FileNotFoundError(f"No live.jsonl found at {session_path}")

    session_ended = False
    yield_count = 0
    caught_up = False

    with open(live_file, "r", encoding="utf-8") as f:
        while True:
            pos = f.tell()
            line = f.readline()

            if line and tail_follow and not line.endswith("\n"):
                f.seek(pos)
                line = ""

            if not line:
                if session_ended or not tail_follow:
                    break
                if not caught_up:
                    caught_up = True
                    if on_caught_up:
                        on_caught_up()
                if stop_follow is not None and stop_follow.is_set():
                    break
                await asyncio.sleep(poll_interval)
                continue

            line = line.strip()
            if not line:
                continue

            try:
                msg_data = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(msg_data, dict):
                continue

            topic = msg_data.get("Type", "")
            datetime_str = msg_data.get("DateTime", "")
            data = msg_data.get("Json")

            if topic == SESSION_END_MARKER:
                if not tail_follow:
                    session_ended = True
                continue

            envelope_ts = _parse_timestamp(datetime_str)
            if not envelope_ts:
                continue

            yield RawLine(topic=topic, data=data, envelope_ts=envelope_ts)
            yield_count += 1

            if not fast and yield_count % 500 == 0:
                await asyncio.sleep(0)

    logger.info(f"FileReader finished: {yield_count} lines from {session_path.name}")


def load_session_info_from_live_jsonl(session_path: Path) -> dict[str, Any]:
    """Load session info from live jsonl."""
    live_file = session_path / "live.jsonl"
    if not live_file.exists():
        return {}
    try:
        with open(live_file, "rb") as f:
            remaining = SESSION_INFO_SCAN_LIMIT_BYTES
            while remaining > 0:
                raw = f.readline(remaining)
                if not raw:
                    break
                remaining -= len(raw)
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    envelope = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(envelope, dict):
                    continue
                if envelope.get("Type") == "SessionInfo":
                    data = envelope.get("Json")
                    return data if isinstance(data, dict) else {}
    except OSError as e:
        logger.warning(f"Failed to read live.jsonl in {session_path.name}: {e}")
    return {}
