import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import lag_log
from app.processing.message_bus import SessionMessageBus
from app.processing.processors.lag_probe_processor import LagProbeProcessor

START = datetime(2026, 7, 3, 15, 17, 27, tzinfo=timezone.utc)


class LagLog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "lag.jsonl"
        for name, value in [("PATH", str(self.path)), ("COMPONENT", "ds"), ("_file", None)]:
            patcher = mock.patch.object(lag_log, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def lines(self):
        return [json.loads(x) for x in self.path.read_text().splitlines()]

    def test_record_writes_component_stage_message_time_key_and_wall_clock(self):
        lag_log.record("emit", "driverDelta:1", START, key=1500, ao=1500)
        line = self.lines()[0]
        self.assertEqual((line["c"], line["s"], line["t"], line["k"], line["ts"]),
                         ("ds", "emit", "driverDelta:1", 1500, int(START.timestamp() * 1000)))
        self.assertGreater(line["w"], line["ts"])

    def test_published_topics_are_always_tracked_telemetry_one_in_ten(self):
        self.assertTrue(lag_log.tracked("driverDelta:3", 7))
        self.assertTrue(lag_log.tracked("lapPrediction:3", 7))
        self.assertTrue(lag_log.tracked("trackCalibration", 7))
        self.assertTrue(lag_log.tracked("liveTelemetry:3", 70))
        self.assertFalse(lag_log.tracked("liveTelemetry:3", 71))
        self.assertFalse(lag_log.tracked("timingData", 70))

    def test_off_without_a_path(self):
        with mock.patch.object(lag_log, "PATH", ""):
            self.assertFalse(lag_log.enabled())

    def test_probe_stamps_only_the_sampled_live_topics(self):
        bus = SessionMessageBus()
        LagProbeProcessor(bus, "qualifying").subscribe()
        bus.emit("liveTelemetry:1", {}, START)
        bus.emit("liveTelemetry:1", {}, START + timedelta(milliseconds=5))
        bus.emit("livePosition:1", {}, START + timedelta(milliseconds=20))
        bus.emit("driverDelta:1", {}, START + timedelta(milliseconds=30))
        self.assertEqual([(x["t"], x["k"]) for x in self.lines()], [("liveTelemetry:1", 0), ("livePosition:1", 20)])


if __name__ == "__main__":
    unittest.main()
