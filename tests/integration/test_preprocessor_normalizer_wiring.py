import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor


def _env(topic: str, dt: str, data) -> str:
    return json.dumps({"Type": topic, "DateTime": dt, "Json": data})


class PreprocessorNormalizerWiring(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Qualifying"
        self.sess.mkdir(parents=True)

        lines = [
            _env("ExtrapolatedClock", "2026-07-18T09:59:50.000Z",
                 {"Utc": "2026-07-18T09:59:48.000Z"}),
            _env("Heartbeat", "2026-07-18T09:59:55.000Z", {}),
        ]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")

    async def test_stream_lag_updates_from_first_message_and_offset_is_correct(self):
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            p = SessionPreProcessor(self.sess, "Qualifying")
        try:
            await p.run()
            self.assertFalse(p.failed)

            self.assertEqual(p._db.get_meta("start_time"), "2026-07-18T09:59:48+00:00")
            self.assertAlmostEqual(float(p._db.get_meta("stream_lag_final")), 2.0, places=3)

            rows = p._db.get_messages_in_range(-1, 10_000)
            heartbeat_rows = [r for r in rows if r[1] == "heartbeat"]
            self.assertEqual(len(heartbeat_rows), 1)
            offset_ms, _topic, _data = heartbeat_rows[0]
            self.assertEqual(offset_ms, 5000)
        finally:
            p._db.close()


class UniversalGateReplacesBothOldMechanisms(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = self.root / "2026" / "1290_Test" / "11330_Qualifying"
        self.sess.mkdir(parents=True)
        si = {"Key": 11330, "Type": "Qualifying", "Name": "Qualifying"}
        self.scheduled_start_utc = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)

        import base64
        import zlib

        def _compress(payload: dict) -> str:
            raw = json.dumps(payload).encode("utf-8")
            co = zlib.compressobj(level=9, wbits=-zlib.MAX_WBITS)
            compressed = co.compress(raw) + co.flush()
            return base64.b64encode(compressed).decode("ascii")

        car_data_z = _compress({"Entries": [
            {"Utc": "2026-07-18T08:00:00.000Z", "Cars": {"1": {"Channels": {"2": 300}}}},
        ]})
        lines = [
            _env("CarData.z", "2026-07-18T08:00:01.000Z", car_data_z),
            _env("SessionInfo", "2026-07-18T10:00:00.000Z", si),
            _env("Heartbeat", "2026-07-18T10:00:05.000Z", {}),
        ]
        (self.sess / "live.jsonl").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    unittest.main()
