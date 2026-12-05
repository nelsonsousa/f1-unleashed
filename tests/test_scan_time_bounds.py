"""Scan time bounds."""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.processing.session import SessionEngine
from app.processing.database import SessionDatabase


def _engine(session_path: Path, db: SessionDatabase) -> SessionEngine:
    e = SessionEngine.__new__(SessionEngine)
    e._session_path = Path(session_path)
    e._db = db
    e._start_time = None
    e._clock = None
    e._duration = 0.0
    return e


class EnsureClockFromDb(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.db = SessionDatabase(self.dir)
        self.db.open()

    def tearDown(self):
        self.db.close()

    def test_no_start_meta_leaves_clock_unset(self):
        e = _engine(self.dir, self.db)
        e._ensure_clock()
        self.assertIsNone(e._clock)
        self.assertIsNone(e._start_time)

    def test_clock_anchored_from_db_meta_with_no_live_jsonl(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        self.db.set_meta("start_time", start.isoformat())
        self.assertFalse((self.dir / "live.jsonl").exists())
        e = _engine(self.dir, self.db)
        e._ensure_clock()
        self.assertIsNotNone(e._clock)
        self.assertEqual(e._start_time, start)

    def test_idempotent_and_never_re_anchors(self):
        start = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)
        self.db.set_meta("start_time", start.isoformat())
        e = _engine(self.dir, self.db)
        e._ensure_clock()
        first_clock = e._clock
        self.db.set_meta("start_time", datetime(2020, 1, 1, tzinfo=timezone.utc).isoformat())
        e._ensure_clock()
        self.assertIs(e._clock, first_clock)
        self.assertEqual(e._start_time, start)

    def test_garbage_meta_does_not_crash(self):
        self.db.set_meta("start_time", "not-a-timestamp")
        e = _engine(self.dir, self.db)
        e._ensure_clock()
        self.assertIsNone(e._clock)


if __name__ == "__main__":
    unittest.main()
