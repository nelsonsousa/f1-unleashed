import asyncio
import base64
import json
import tempfile
import unittest
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from app.processing.file_reader import RawLine
from app.processing.preprocessor import SessionPreProcessor
from app.processing.stream_normalizer import StreamNormalizer

ARRIVAL = datetime.fromisoformat("2026-11-28T14:15:04+00:00")
OLD = datetime.fromisoformat("2026-11-27T18:21:51+00:00")


def _z(payload):
    co = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    return base64.b64encode(co.compress(json.dumps(payload).encode()) + co.flush()).decode()


def _iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def _car(*stamps):
    return _z({"Entries": [{"Utc": _iso(s), "Cars": {"44": {"Channels": {"2": 1}}}} for s in stamps]})


def _pos(*stamps):
    return _z({"Position": [{"Timestamp": _iso(s), "Entries": {"44": {"X": 1, "Y": 2}}} for s in stamps]})


class NormalizerDropsStaleSamples(unittest.TestCase):

    def _run(self, topic, data):
        seen = []
        norm = StreamNormalizer(arrival_listener=lambda t, num, wall: seen.append(num))
        out = norm.process_line(RawLine(topic, data, ARRIVAL)) + norm.flush()
        return norm, out, seen

    def test_previous_session_cardata_sample_is_ignored(self):
        norm, out, seen = self._run("CarData.z", _car(OLD))
        self.assertEqual(out, [])
        self.assertEqual(seen, [])
        self.assertIsNone(norm.reference_utc)

    def test_previous_session_position_sample_is_ignored(self):
        norm, out, seen = self._run("Position.z", _pos(OLD))
        self.assertEqual(out, [])
        self.assertEqual(seen, [])

    def test_only_the_stale_samples_of_a_mixed_packet_are_ignored(self):
        fresh = ARRIVAL - timedelta(seconds=1)
        norm, out, seen = self._run("CarData.z", _car(OLD, fresh))
        self.assertEqual([m.utc_timestamp for m in out], [fresh])
        self.assertEqual(seen, ["44"])
        self.assertEqual(norm.reference_utc, fresh)

    def test_sample_exactly_ten_minutes_old_is_kept_and_older_is_not(self):
        edge = ARRIVAL - timedelta(minutes=10)
        _, out, _ = self._run("Position.z", _pos(edge - timedelta(milliseconds=1), edge))
        self.assertEqual([m.utc_timestamp for m in out], [edge])


class PreprocessorStartTime(unittest.IsolatedAsyncioTestCase):

    async def _start_time(self, tail_follow):
        root = Path(tempfile.mkdtemp())
        sess = root / "2026" / "Test_2026-11-29" / "Practice3"
        sess.mkdir(parents=True)
        lines = []
        for topic, data, at in (
                ("CarData.z", _car(OLD), ARRIVAL),
                ("Position.z", _pos(OLD), ARRIVAL),
                ("CarData.z", _car(ARRIVAL), ARRIVAL + timedelta(seconds=1)),
                ("Position.z", _pos(ARRIVAL), ARRIVAL + timedelta(seconds=1))):
            lines.append(json.dumps({"Type": topic, "Json": data, "DateTime": _iso(at)}))
        (sess / "live.jsonl").write_text("\n".join(lines) + "\n")
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=root / "session.db"):
            pre = SessionPreProcessor(sess, "practice")
        try:
            with mock.patch.object(SessionPreProcessor, "_start_track_map_build"):
                await asyncio.wait_for(pre.run(
                    tail_follow=tail_follow,
                    on_caught_up=pre._stop_follow.set if tail_follow else None,
                    force=not tail_follow), 30)
            return pre._db.get_meta("start_time")
        finally:
            pre.close()

    async def test_reprocessing_starts_at_the_first_fresh_sample(self):
        self.assertEqual(await self._start_time(False), ARRIVAL.isoformat())

    async def test_live_follow_starts_at_the_first_fresh_sample(self):
        self.assertEqual(await self._start_time(True), ARRIVAL.isoformat())


if __name__ == "__main__":
    unittest.main()
