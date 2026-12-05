"""Race lap1 sf line offset 3 hn6i j36."""
import asyncio
import json
import sqlite3
import unittest
from pathlib import Path

from app.processing.database import transient_db_path
from app.processing.preprocessor import SessionPreProcessor

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PROJECT_ROOT = REPO_ROOT.parent.parent
SESSION_PATH = (PROJECT_ROOT / "data" / "archive" / "cdn" / "livetiming_cache"
                / "2026" / "1292_Zandvoort" / "11348_Sprint")

MIN_REAL_LAP_DURATION_S = 15.0

BEHIND_SF_LINE_CARS = ["5", "10", "18", "22", "23", "30", "31", "41", "43", "44", "77", "87"]
AHEAD_OF_SF_LINE_CARS = ["1", "3", "12", "16", "63", "81"]
PIT_LANE_START_CARS = ["11", "14", "55"]


def _lap_buffer(conn: sqlite3.Connection, num: str, lap_no: int):
    row = conn.execute(
        "SELECT data FROM messages WHERE topic = ? ORDER BY offset_ms DESC LIMIT 1",
        (f"telemetryLap:{num}:{lap_no}",),
    ).fetchone()
    return json.loads(row[0]) if row else None


@unittest.skipUnless(
    SESSION_PATH.exists(),
    f"Zandvoort sprint golden capture not present at {SESSION_PATH}",
)
class RaceLap1SFLineOffsetTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        db_path = transient_db_path(SESSION_PATH)
        if db_path.exists():
            db_path.unlink()

        pp = SessionPreProcessor(SESSION_PATH, "race")
        asyncio.run(pp.run(tail_follow=False))
        cls._preprocessor_failed = pp.failed

        cls._conn = sqlite3.connect(str(db_path))

    @classmethod
    def tearDownClass(cls):
        cls._conn.close()

    def test_build_succeeded(self):
        self.assertFalse(
            self._preprocessor_failed,
            "SessionPreProcessor.run() reported a build failure -- the "
            "fixture itself is broken, not the counter under test",
        )

    def _lap1_duration_s(self, num: str) -> float:
        buf = _lap_buffer(self._conn, num, 1)
        self.assertIsNotNone(
            buf, f"car {num}: no telemetryLap:{num}:1 committed at all -- "
            "fixture or session-type inference broken, not a real measurement"
        )
        self.assertTrue(buf, f"car {num}: telemetryLap:{num}:1 buffer is empty")
        start_ms = buf[0][0]
        end_ms = buf[-1][0]
        return (end_ms - start_ms) / 1000.0

    def test_drivers_starting_behind_sf_line_get_a_full_length_lap_one(self):
        short_laps = []
        for num in BEHIND_SF_LINE_CARS:
            dur = self._lap1_duration_s(num)
            if dur < MIN_REAL_LAP_DURATION_S:
                short_laps.append(f"car {num}: telemetryLap:{num}:1 lasted {dur:.1f}s")

        self.assertEqual(
            short_laps, [],
            "cars starting behind the S/F line got a spurious short "
            "telemetryLap:<num>:1 instead of a full lap -- the free-running "
            "car.lap counter numbers the grid-to-first-crossing rump as "
            "Lap 1 with no sanity check on segment length:\n"
            + "\n".join(short_laps)
        )

    def test_drivers_starting_ahead_of_sf_line_already_get_a_full_length_lap_one(self):
        short_laps = []
        for num in AHEAD_OF_SF_LINE_CARS:
            dur = self._lap1_duration_s(num)
            if dur < MIN_REAL_LAP_DURATION_S:
                short_laps.append(f"car {num}: telemetryLap:{num}:1 lasted {dur:.1f}s")

        self.assertEqual(short_laps, [])

    def test_pit_lane_starters_already_get_a_full_length_lap_one(self):
        short_laps = []
        for num in PIT_LANE_START_CARS:
            dur = self._lap1_duration_s(num)
            if dur < MIN_REAL_LAP_DURATION_S:
                short_laps.append(f"car {num}: telemetryLap:{num}:1 lasted {dur:.1f}s")

        self.assertEqual(short_laps, [])


if __name__ == "__main__":
    unittest.main()
