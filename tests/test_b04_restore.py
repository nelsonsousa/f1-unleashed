"""B04 restore."""
import json
import tempfile
import unittest
from pathlib import Path

from app.processing.database import SessionDatabase


class B04Restore(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.db = SessionDatabase(self.dir, db_path=self.dir / "b.db")
        self.db.open()
        self.db.save_messages([
            (100, "livePosition:44", json.dumps({"x": 1, "y": 1, "dp": 0.1})),
            (200, "livePosition:44", json.dumps({"x": 3, "y": 3, "dp": 0.3})),
            (150, "livePosition:63", json.dumps({"x": 2, "y": 2, "dp": 0.2})),
            (300, "livePosition:63", json.dumps({"x": 4, "y": 4, "dp": 0.4})),
        ])

    def tearDown(self):
        self.db.close()

    def test_latest_position_merges_partial_newest_wins(self):
        state = self.db.get_state_at(300)
        self.assertEqual(state["livePosition:44"]["data"], {"x": 3, "y": 3, "dp": 0.3})
        self.assertEqual(state["livePosition:63"]["data"], {"x": 4, "y": 4, "dp": 0.4})

    def test_latest_position_respects_offset(self):
        state = self.db.get_state_at(150)
        self.assertEqual(state["livePosition:44"]["data"], {"x": 1, "y": 1, "dp": 0.1})
        self.assertEqual(state["livePosition:63"]["data"], {"x": 2, "y": 2, "dp": 0.2})

    def test_restore_includes_latest_driver_delta_and_reference(self):
        self.db.save_messages([
            (50, "driverReference:44", json.dumps({"DRY": {"full_ms": 90000}, "INTER": None, "WET": None})),
            (120, "driverDelta:44", json.dumps({"deltaMs": -5})),
            (180, "driverDelta:44", json.dumps({"deltaMs": 7})),
            (400, "driverDelta:44", json.dumps({"deltaMs": 9})),
        ])
        state = self.db.get_state_at(300)
        self.assertEqual(state.get("driverDelta:44"), {"data": {"deltaMs": 7}, "offset_ms": 180})
        self.assertEqual(state.get("driverReference:44"),
                         {"data": {"DRY": {"full_ms": 90000}, "INTER": None, "WET": None}, "offset_ms": 50})

    def test_restore_still_excludes_telemetry(self):
        self.db.save_messages([
            (100, "telemetryLap:44:1", json.dumps({})),
            (100, "liveTelemetry:44", json.dumps({})),
        ])
        state = self.db.get_state_at(300)
        self.assertEqual([t for t in state if t.startswith(("telemetryLap:", "liveTelemetry:"))], [])


if __name__ == "__main__":
    unittest.main()
