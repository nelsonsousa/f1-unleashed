import asyncio
import tempfile
import threading
import unittest
from pathlib import Path

from app.processing.database import SessionDatabase


class _BlockingConn:
    def __init__(self, real, entered, release):
        self._real = real
        self._entered = entered
        self._release = release
        self.closed_while_inflight = False
        self.inflight = False

    def executemany(self, sql, rows):
        self.inflight = True
        self._entered.set()
        self._release.wait(5)
        self.inflight = False
        return self._real.executemany(sql, rows)

    def commit(self):
        return self._real.commit()

    def close(self):
        if self.inflight:
            self.closed_while_inflight = True
        return self._real.close()


class CloseWaitsForInflightSave(unittest.TestCase):
    def test_close_after_cancelled_save_does_not_close_under_the_thread(self):
        d = Path(tempfile.mkdtemp())
        db = SessionDatabase(d, db_path=d / "t.db")
        db.open()
        entered = threading.Event()
        release = threading.Event()
        conn = _BlockingConn(db._conn, entered, release)
        db._conn = conn
        errors = []

        async def scenario():
            task = asyncio.ensure_future(
                asyncio.to_thread(db.save_messages, [(1, "t", "{}")]))
            while not entered.is_set():
                await asyncio.sleep(0.01)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            threading.Timer(0.3, release.set).start()
            try:
                db.close()
            except Exception as e:
                errors.append(e)

        asyncio.run(scenario())
        release.set()
        self.assertFalse(conn.closed_while_inflight)
        self.assertEqual(errors, [])
        self.assertIsNone(db._conn)


if __name__ == "__main__":
    unittest.main()
