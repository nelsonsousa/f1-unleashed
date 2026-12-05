import json
import tempfile
import unittest
from pathlib import Path

from app.processing.database import SessionDatabase


def row(offset, topic, **data):
    return (offset, topic, json.dumps(data))


class OutOfOrderBackfillRows(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = SessionDatabase(Path(self._tmp.name), Path(self._tmp.name) / "s.db")
        self.db.open()
        self.addCleanup(self.db.close)
        self.db.save_messages([
            row(1000, "livePosition:1", at="lock"),
            row(1000, "liveTelemetry:1", at="lock"),
        ])
        self.mark = self.db.get_max_rowid()
        self.db.save_messages(
            [row(o, "livePosition:1", at=o) for o in (100, 200, 300, 400, 500, 600)]
            + [row(o, "liveTelemetry:1", at=o) for o in (150, 250, 350)])

    def test_ac8_range_read_orders_backfill_by_offset(self):
        out = self.db.get_messages_in_range(0, 1000)
        offsets = [o for o, _, _ in out]
        self.assertEqual(offsets, sorted(offsets))
        self.assertEqual(len(out), 11)

    def test_ac8_state_at_a_held_offset_returns_the_backfill_position_row(self):
        state = self.db.get_state_at(300)
        self.assertEqual(state["livePosition:1"]["data"], {"at": 300})
        self.assertNotIn("liveTelemetry:1", state)

    def test_ac8_edge_is_the_maximum_offset(self):
        edge = self.db._conn.execute("SELECT MAX(offset_ms) FROM messages").fetchone()[0]
        self.assertEqual(edge, 1000)

    def test_ac9_late_scan_delivers_committed_backfill_exactly_once(self):
        late, new_mark = self.db.get_late_messages(self.mark, 2000)
        self.assertEqual([o for o, _, _ in late], [100, 150, 200, 250, 300, 350, 400, 500, 600])
        again, _ = self.db.get_late_messages(new_mark, 2000)
        self.assertEqual(again, [])

    def test_ac13_seek_into_the_held_window_restores_and_streams_the_backfill(self):
        state = self.db.get_state_at(250)
        self.assertEqual(state["livePosition:1"]["data"], {"at": 200})
        rows = self.db.get_messages_in_range(250, 600)
        self.assertEqual([o for o, _, _ in rows], [300, 350, 400, 500, 600])


if __name__ == "__main__":
    unittest.main()
