import asyncio
import json
import sqlite3
import unittest
from pathlib import Path

from app.processing.database import transient_db_path
from app.processing.preprocessor import SessionPreProcessor

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
GOLDEN = REPO_ROOT.parent.parent / "regression" / "golden"

SESSION_PATH = GOLDEN / "silverstone-race-cdn" / "11326_Race"


def _last_row(conn: sqlite3.Connection, topic: str):
    row = conn.execute(
        "SELECT data FROM messages WHERE topic = ? ORDER BY offset_ms DESC LIMIT 1",
        (topic,),
    ).fetchone()
    return json.loads(row[0]) if row else None


@unittest.skipUnless(GOLDEN.exists(), f"golden fixture set not present at {GOLDEN}")
@unittest.skipUnless(SESSION_PATH.exists(),
                      f"silverstone-race-cdn golden capture not present at {SESSION_PATH}")
class LiveLapPermanentOffsetTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        db_path = transient_db_path(SESSION_PATH)
        if db_path.exists():
            db_path.unlink()

        pp = SessionPreProcessor(SESSION_PATH, "race")
        asyncio.run(pp.run(tail_follow=False))
        cls._preprocessor_failed = pp.failed

        cls._conn = sqlite3.connect(str(db_path))

        cls._drivers = sorted({
            row[0].split(":", 1)[1]
            for row in cls._conn.execute(
                "SELECT DISTINCT topic FROM messages WHERE topic LIKE 'driverLaps:%'"
            ).fetchall()
        })

    @classmethod
    def tearDownClass(cls):
        cls._conn.close()

    def test_build_succeeded(self):
        self.assertFalse(self._preprocessor_failed,
                          "SessionPreProcessor.run() reported a build failure -- "
                          "the fixture itself is broken, not the counter under test")
        self.assertTrue(self._drivers, "no driverLaps:* topics found -- fixture or "
                         "session-type inference broken, not a real measurement")

    def test_no_driver_ends_session_with_live_lap_offset_from_current_lap(self):
        offset_drivers = []
        for num in self._drivers:
            authoritative = _last_row(self._conn, f"driverLaps:{num}")
            live = _last_row(self._conn, f"liveTelemetry:{num}")
            if authoritative is None or live is None:
                continue
            current_lap = authoritative.get("currentLap")
            live_lap = live.get("lap")
            if current_lap is None or live_lap is None:
                continue
            if live_lap != current_lap:
                offset_drivers.append(
                    f"car {num}: live_lap={live_lap} currentLap={current_lap} "
                    f"(offset {live_lap - current_lap:+d})"
                )

        self.assertEqual(
            offset_drivers, [],
            "cars ended the session with a permanently offset liveTelemetry.lap "
            "counter (live_lap never resyncs after the first currentLap bump -- "
            "data-investigation.md §6.1/§10):\n" + "\n".join(offset_drivers)
        )


if __name__ == "__main__":
    unittest.main()
