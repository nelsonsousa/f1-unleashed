"""Subscribe json race session type misdetect."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor


def _env(topic: str, dt: str, data) -> str:
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


class SessionTypeComesFromLiveJsonlWhenSubscribeJsonMissing(unittest.IsolatedAsyncioTestCase):
    """Session type comes from live jsonl when subscribe json missing."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Qualifying"
        self.sess.mkdir(parents=True)
        si = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}
        lines = [
            _env("SessionInfo", "2026-07-18T10:00:00.000Z", si),
            _env("Heartbeat", "2026-07-18T10:00:05.000Z", {}),
        ]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    async def test_missing_subscribe_json_still_detects_qualifying_session(self):
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            p = SessionPreProcessor(self.sess, "")
        try:
            await p.run()
            self.assertFalse(p.failed)
            self.assertEqual(
                p._session_type, "qualifying",
                "the real session is qualifying (per the SessionInfo in live.jsonl)",
            )
        finally:
            p._db.close()


class SessionTypeComesFromLiveJsonlWhenSubscribeJsonMalformed(unittest.IsolatedAsyncioTestCase):
    """Session type comes from live jsonl when subscribe json malformed."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1291_Test" / "11331_Race"
        self.sess.mkdir(parents=True)
        (self.sess / "subscribe.json").write_text('{"SessionInfo": {"Type": "Race", "Na')
        si = {"Key": 11331, "Type": "Race", "Name": "Race"}
        lines = [
            _env("SessionInfo", "2026-07-18T14:00:00.000Z", si),
            _env("Heartbeat", "2026-07-18T14:00:05.000Z", {}),
        ]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    async def test_malformed_subscribe_json_is_ignored_and_race_session_detected(self):
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            p = SessionPreProcessor(self.sess, "")
        try:
            await p.run()
            self.assertFalse(p.failed)
            self.assertEqual(
                p._session_type, "race",
                "the real session is race (per the SessionInfo in live.jsonl)",
            )
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
