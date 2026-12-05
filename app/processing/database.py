"""Database."""

import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

from app.config import TMP_DIR as TRANSIENT_DB_DIR
from app.processing import topics

_RESTORE_EXCLUDE_PREFIXES = (topics.TELEMETRY_LAP_PREFIX, "liveTelemetry:")
_RESTORE_EXCLUDE_EXACT = frozenset({topics.RACE_CONTROL_MESSAGE})


def transient_db_path(session_path: Path) -> Path:
    """Transient db path."""
    name = "_".join(session_path.parts[-3:]) or session_path.name
    safe = "".join(c if (c.isalnum() or c in "._-") else "_" for c in name)
    TRANSIENT_DB_DIR.mkdir(parents=True, exist_ok=True)
    return TRANSIENT_DB_DIR / f"{safe}.db"


SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    offset_ms    INTEGER NOT NULL,
    topic        TEXT NOT NULL,
    data         TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_msg_topic_offset ON messages (topic, offset_ms);
CREATE INDEX IF NOT EXISTS idx_msg_offset ON messages (offset_ms);

CREATE TABLE IF NOT EXISTS processing_meta (
    key         TEXT PRIMARY KEY,
    value       TEXT
);
"""

EXPECTED_COLUMNS = {
    "messages": ["offset_ms", "topic", "data"],
}


class SessionDatabase:
    """Session database."""

    def __init__(self, session_path: Path, db_path: Optional[Path] = None):
        self._db_path = db_path or transient_db_path(session_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: Optional[sqlite3.Connection] = None
        self._write_lock = threading.Lock()

    def open(self) -> None:
        """Open."""
        self._conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        for table, expected in EXPECTED_COLUMNS.items():
            rows = self._conn.execute(
                f"PRAGMA table_info({table})"
            ).fetchall()
            if rows:
                cur = [r[1] for r in rows]
                if cur != expected:
                    self._conn.execute(f"DROP TABLE {table}")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        """Close."""
        with self._write_lock:
            if self._conn:
                self._conn.close()
                self._conn = None

    def reset(self) -> None:
        """Reset."""
        self._conn.execute("DELETE FROM messages")
        self._conn.commit()

    def save_messages(self, messages: list[tuple]) -> None:
        """Save messages."""
        with self._write_lock:
            self._conn.executemany(
                "INSERT INTO messages (offset_ms, topic, data) VALUES (?, ?, ?)",
                messages,
            )
            self._conn.commit()

    def get_state_at(self, offset_ms: int) -> dict[str, Any]:
        """Get state at."""
        out = {}
        for (topic,) in self._conn.execute("SELECT DISTINCT topic FROM messages"):
            if topic in _RESTORE_EXCLUDE_EXACT:
                continue
            if any(topic.startswith(p) for p in _RESTORE_EXCLUDE_PREFIXES):
                continue
            row = self._conn.execute(
                "SELECT data, offset_ms FROM messages "
                "WHERE topic = ? AND offset_ms <= ? ORDER BY offset_ms DESC LIMIT 1",
                (topic, offset_ms),
            ).fetchone()
            if row is None and topic == "driverList":
                row = self._conn.execute(
                    "SELECT data, offset_ms FROM messages "
                    "WHERE topic = ? ORDER BY offset_ms LIMIT 1",
                    (topic,),
                ).fetchone()
            if row is not None:
                out[topic] = {"data": json.loads(row[0]), "offset_ms": row[1]}
        return out

    def get_messages_in_range(
        self, from_ms: int, to_ms: int, max_rowid: int | None = None
    ) -> list[tuple[int, str, Any]]:
        """Get messages in range."""
        if max_rowid is None:
            rows = self._conn.execute(
                """SELECT offset_ms, topic, data FROM messages
                   WHERE offset_ms > ? AND offset_ms <= ?
                   ORDER BY offset_ms""",
                (from_ms, to_ms),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """SELECT offset_ms, topic, data FROM messages
                   WHERE offset_ms > ? AND offset_ms <= ? AND rowid <= ?
                   ORDER BY offset_ms""",
                (from_ms, to_ms, max_rowid),
            ).fetchall()
        return [(r[0], r[1], json.loads(r[2])) for r in rows]

    def get_max_rowid(self) -> int:
        """Get max rowid."""
        row = self._conn.execute("SELECT MAX(rowid) FROM messages").fetchone()
        return row[0] if row and row[0] is not None else 0

    def get_late_messages(
        self, after_rowid: int, max_offset_ms: int, up_to_rowid: int | None = None
    ) -> tuple[list[tuple[int, str, Any]], int]:
        """Get late messages."""
        if up_to_rowid is None:
            rows = self._conn.execute(
                """SELECT offset_ms, topic, data FROM messages NOT INDEXED
                   WHERE rowid > ? AND offset_ms <= ?
                   ORDER BY offset_ms""",
                (after_rowid, max_offset_ms),
            ).fetchall()
            mark = self.get_max_rowid()
        else:
            rows = self._conn.execute(
                """SELECT offset_ms, topic, data FROM messages NOT INDEXED
                   WHERE rowid > ? AND rowid <= ? AND offset_ms <= ?
                   ORDER BY offset_ms""",
                (after_rowid, up_to_rowid, max_offset_ms),
            ).fetchall()
            mark = up_to_rowid
        return [(r[0], r[1], json.loads(r[2])) for r in rows], mark

    def get_telemetry(self, driver: str, lap: int) -> Optional[Any]:
        """Get telemetry."""
        row = self._conn.execute(
            "SELECT data FROM messages WHERE topic = ? ORDER BY offset_ms DESC LIMIT 1",
            (topics.telemetry_lap(driver, lap),),
        ).fetchone()
        return json.loads(row[0]) if row else None

    def get_topic_history(self, topic: str, max_offset_ms: int) -> list[Any]:
        """Get topic history."""
        rows = self._conn.execute(
            "SELECT data FROM messages WHERE topic = ? AND offset_ms <= ? ORDER BY offset_ms",
            (topic, max_offset_ms),
        ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def get_topic_prefix_history(self, prefix: str,
                                 max_offset_ms: int) -> list[tuple[str, Any]]:
        """Get topic prefix history."""
        rows = self._conn.execute(
            "SELECT topic, data FROM messages "
            "WHERE topic >= ? AND topic < ? AND offset_ms <= ? "
            "ORDER BY offset_ms",
            (prefix, prefix + "\uffff", max_offset_ms),
        ).fetchall()
        return [(r[0], json.loads(r[1])) for r in rows]

    def list_lap_telemetry(self, max_offset_ms: int) -> list[tuple[str, int, int]]:
        """List lap telemetry."""
        rows = self._conn.execute(
            "SELECT topic, length(data) FROM messages "
            "WHERE topic >= ? AND topic < ? AND offset_ms <= ?",
            (topics.TELEMETRY_LAP_PREFIX, topics.TELEMETRY_LAP_PREFIX + "\uffff", max_offset_ms),
        ).fetchall()
        out = []
        for topic, dlen in rows:
            parts = topic.split(":")
            if len(parts) == 3:
                try:
                    out.append((parts[1], int(parts[2]), dlen or 0))
                except ValueError:
                    pass
        return out

    def set_meta(self, key: str, value: str) -> None:
        """Set meta."""
        self._conn.execute(
            "INSERT OR REPLACE INTO processing_meta (key, value) VALUES (?, ?)",
            (key, value),
        )
        self._conn.commit()

    def get_meta(self, key: str) -> Optional[str]:
        """Get meta."""
        row = self._conn.execute(
            "SELECT value FROM processing_meta WHERE key = ?",
            (key,),
        ).fetchone()
        return row[0] if row else None
