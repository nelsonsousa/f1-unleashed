import tempfile
import time
import unittest
from pathlib import Path

from app.processing.database import SessionDatabase

ROWS = 300_000


class LateRowsQueryIsCheap(unittest.TestCase):
    """Late rows query is cheap."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.db = SessionDatabase(root / "s", db_path=root / "s.db")
        self.db.open()
        self.addCleanup(self.db.close)
        self.db._conn.executemany(
            "INSERT INTO messages (offset_ms, topic, data) VALUES (?, 'heartbeat', '{}')",
            ((i,) for i in range(ROWS)))
        self.db._conn.commit()

    def test_query_does_not_walk_the_offset_index(self):
        statements = []
        self.db._conn.set_trace_callback(statements.append)
        self.db.get_late_messages(ROWS, ROWS - 1)
        self.db._conn.set_trace_callback(None)
        scans = [sql for sql in statements if "rowid >" in sql and "offset_ms <=" in sql]
        self.assertTrue(scans)
        for sql in scans:
            plan = " ".join(str(r[3]) for r in self.db._conn.execute("EXPLAIN QUERY PLAN " + sql))
            self.assertNotIn("idx_msg_offset", plan, sql)

    def test_scan_at_the_data_edge_on_a_large_database_is_fast(self):
        t0 = time.perf_counter()
        for _ in range(20):
            rows, mark = self.db.get_late_messages(ROWS, ROWS - 1)
        per_call_ms = (time.perf_counter() - t0) * 1000 / 20
        self.assertEqual(rows, [])
        self.assertEqual(mark, ROWS)
        self.assertLess(per_call_ms, 5.0)

    def test_rows_behind_the_playhead_written_after_the_mark_are_still_returned_in_offset_order(self):
        self.db._conn.executemany(
            "INSERT INTO messages (offset_ms, topic, data) VALUES (?, 'late', '{}')",
            [(250,), (100,), (ROWS + 10,)])
        self.db._conn.commit()
        rows, mark = self.db.get_late_messages(ROWS, ROWS - 1)
        self.assertEqual([(r[0], r[1]) for r in rows], [(100, "late"), (250, "late")])
        self.assertEqual(mark, ROWS + 3)
