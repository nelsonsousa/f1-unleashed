import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor


def _line(topic: str, envelope_dt: str, payload: dict) -> str:
    return json.dumps({"Type": topic, "DateTime": envelope_dt, "Json": payload})


def _session_info(status: str, start_date: str, gmt_offset: str, key: int = 99001,
                   session_type: str = "Practice", number: int = 1,
                   name: str = "Practice 1") -> dict:
    return {
        "Key": key,
        "Type": session_type,
        "Number": number,
        "Name": name,
        "SessionStatus": status,
        "StartDate": start_date,
        "GmtOffset": gmt_offset,
        "Meeting": {"Name": "Test Grand Prix",
                    "Circuit": {"ShortName": "Test Circuit"}},
    }


class _Harness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "Test_GP" / "99001_Practice_1"
        self.sess.mkdir(parents=True)

    def _write_lines(self, lines: list[str]) -> None:
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    def _make(self) -> SessionPreProcessor:
        with mock.patch("app.processing.database.transient_db_path",
                         return_value=self.root / "session.db"):
            return SessionPreProcessor(self.sess, "Practice")

    async def _run_and_get_event_rows(self, lines: list[str]) -> list[str]:
        self._write_lines(lines)
        p = self._make()
        try:
            await p.run()
            conn: sqlite3.Connection = p._db._conn
            rows = conn.execute(
                "SELECT data FROM messages WHERE topic = 'event' ORDER BY offset_ms"
            ).fetchall()
            return [json.loads(r[0]) for r in rows]
        finally:
            p._db.close()


class SpaFP1GreenFlagKeptControl(_Harness):
    async def test_green_flag_marker_is_present(self):
        lines = [
            _line("ExtrapolatedClock", "2026-07-17T11:17:15.492795",
                  {"Utc": "2026-07-17T11:17:13.5257719Z", "Remaining": "01:00:00"}),
            _line("SessionInfo", "2026-07-17T11:17:15.492795",
                  _session_info("Inactive", "2026-07-17T13:30:00", "02:00:00")),
            _line("SessionStatus", "2026-07-17T11:30:02.095054",
                  {"Status": "Started", "Started": "Started"}),
        ]
        events = await self._run_and_get_event_rows(lines)
        self.assertIn("GREEN", events, "Spa FP1 (control, +128ms margin) must "
                       "keep its session-start GREEN marker")


class MiamiFP1StartDateThirtyMinutesLate(_Harness):
    async def test_green_flag_marker_kept_when_start_date_is_after_real_start(self):
        lines = [
            _line("ExtrapolatedClock", "2026-05-01T16:00:00.000000",
                  {"Utc": "2026-05-01T15:59:58.0000000Z", "Remaining": "01:00:00"}),
            _line("SessionInfo", "2026-05-01T16:00:00.000000",
                  _session_info("Inactive", "2026-05-01T12:30:00", "-04:00:00",
                                 key=99005)),
            _line("SessionStatus", "2026-05-01T16:00:04.417000",
                  {"Status": "Started", "Started": "Started"}),
        ]
        events = await self._run_and_get_event_rows(lines)
        self.assertIn("GREEN", events)


if __name__ == "__main__":
    unittest.main()
