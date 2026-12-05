"""Preprocessor dedup gate reorder."""
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor


def _env(topic: str, dt: str, data) -> str:
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


class PreScheduledStartDuplicateCannotPoisonDedupState(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Qualifying"
        self.sess.mkdir(parents=True)
        self.si = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}
        self.scheduled_start_utc = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)

    async def test_gate_dropped_pre_session_duplicate_does_not_suppress_the_real_one(self):
        lines = [
            _env("TrackStatus", "2026-07-18T08:00:00.000Z", {"Status": "1", "Message": "AllClear"}),
            _env("SessionInfo", "2026-07-18T10:00:00.000Z", self.si),
            _env("TrackStatus", "2026-07-18T10:00:02.000Z", {"Status": "1", "Message": "AllClear"}),
        ]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            p = SessionPreProcessor(
                self.sess, "Qualifying",
                scheduled_start_utc=self.scheduled_start_utc,
            )

        emitted_track_status = []
        real_emit = p._bus.emit

        def _spy_emit(topic, data, clock_time):
            if topic == "TrackStatus":
                emitted_track_status.append(data)
            return real_emit(topic, data, clock_time)

        p._bus.emit = _spy_emit

        try:
            await p.run()
            self.assertFalse(p.failed)

            self.assertEqual(len(emitted_track_status), 1)
            self.assertEqual(emitted_track_status[0], {"Status": "1", "Message": "AllClear"})
        finally:
            p._db.close()


class DedupIsAlwaysOnNowNotAccidentallyDisabled(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Qualifying"
        self.sess.mkdir(parents=True)
        self.si = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}

    async def test_post_gate_duplicate_content_is_suppressed(self):
        lines = [
            _env("SessionInfo", "2026-07-18T10:00:00.000Z", self.si),
            _env("TrackStatus", "2026-07-18T10:00:02.000Z", {"Status": "1", "Message": "AllClear"}),
            _env("TrackStatus", "2026-07-18T10:00:04.000Z", {"Status": "1", "Message": "AllClear"}),
        ]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            p = SessionPreProcessor(self.sess, "Qualifying")

        emitted_track_status = []
        real_emit = p._bus.emit

        def _spy_emit(topic, data, clock_time):
            if topic == "TrackStatus":
                emitted_track_status.append(data)
            return real_emit(topic, data, clock_time)

        p._bus.emit = _spy_emit

        try:
            await p.run()
            self.assertFalse(p.failed)
            self.assertEqual(
                len(emitted_track_status), 1,
                "the second, identical-content TrackStatus must be "
                "suppressed by continuous dedup -- dedup is always-on now, "
                "not accidentally disabled by the set_dedup_enabled() removal",
            )
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
