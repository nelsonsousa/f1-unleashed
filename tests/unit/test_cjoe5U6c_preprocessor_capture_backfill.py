"""Cjoe5 u6c preprocessor capture backfill."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor

START = datetime(2026, 7, 18, 10, 0, 0, tzinfo=timezone.utc)


def _make() -> SessionPreProcessor:
    root = Path(tempfile.mkdtemp())
    sess = root / "2026" / "1290_Test" / "11330_Race"
    sess.mkdir(parents=True)
    with mock.patch("app.processing.database.transient_db_path",
                    return_value=root / "session.db"):
        return SessionPreProcessor(sess, "Race")


def _at(ms: int) -> datetime:
    return START + timedelta(milliseconds=ms)


class OutputOffsetMs(unittest.TestCase):

    def setUp(self):
        self.p = _make()
        self.p._start_time = START

    def test_a_live_topic_gets_the_millisecond_offset_from_the_start_time(self):
        self.assertEqual(self.p._output_offset_ms("livePosition:1", _at(1234)), 1234)

    def test_an_offset_before_the_start_time_is_negative_not_dropped_here(self):
        self.assertEqual(self.p._output_offset_ms("livePosition:1", _at(-500)), -500)

    def test_a_raw_feed_topic_has_no_output_offset(self):
        self.assertIsNone(self.p._output_offset_ms("CarData.z", _at(1000)))

    def test_a_tilde_topic_has_no_output_offset(self):
        self.assertIsNone(self.p._output_offset_ms("~anything", _at(1000)))

    def test_an_internal_topic_has_no_output_offset(self):
        self.assertIsNone(self.p._output_offset_ms("qualifyingPart", _at(1000)))

    def test_internal_topic_prefixes_have_no_output_offset(self):
        self.assertIsNone(self.p._output_offset_ms("driverSectorLap:44", _at(1000)))

    def test_driver_delta_is_persisted_with_consecutive_duplicates_dropped(self):
        self.assertEqual(self.p._output_offset_ms("driverDelta:44", _at(1000)), 1000)
        self.p._capture_output("driverDelta:44", {"deltaMs": 5}, _at(1000))
        self.p._capture_output("driverDelta:44", {"deltaMs": 5}, _at(1100))
        self.p._capture_output("driverDelta:44", {"deltaMs": 6}, _at(1200))
        self.assertEqual([(o, t) for o, t, _j in self.p._output_buffer],
                         [(1000, "driverDelta:44"), (1200, "driverDelta:44")])

    def test_no_start_time_means_no_output_offset(self):
        self.p._start_time = None
        self.assertIsNone(self.p._output_offset_ms("livePosition:1", _at(1000)))




if __name__ == "__main__":
    unittest.main()
