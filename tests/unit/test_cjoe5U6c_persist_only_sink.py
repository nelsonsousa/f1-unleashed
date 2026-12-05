import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.message_bus import SessionMessageBus
from tests.unit.held_telemetry_harness import (
    CALIBRATION,
    CENTRELINE_M,
    T0,
    at,
    car_data_message,
    position_message,
    small_cars,
)


class PersistOnlySinkSelection(unittest.TestCase):

    def test_a_dedicated_persist_only_sink_takes_precedence_over_the_persist_sink(self):
        bus = SessionMessageBus()
        normal, dedicated = [], []
        bus.set_persist_sink(lambda t, d, ct: normal.append(t))
        bus.set_persist_only_sink(lambda t, d, ct: dedicated.append(t))
        bus.emit_persist_only("livePosition:1", {"x": 1}, T0)
        bus.emit("livePosition:1", {"x": 2}, T0)
        self.assertEqual(dedicated, ["livePosition:1"])
        self.assertEqual(normal, ["livePosition:1"])




if __name__ == "__main__":
    unittest.main()
