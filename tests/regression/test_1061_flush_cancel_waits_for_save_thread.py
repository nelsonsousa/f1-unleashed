import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor


class _FakeDb:
    def __init__(self):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.inflight = False

    def save_messages(self, messages):
        self.inflight = True
        self.entered.set()
        self.release.wait(5)
        self.inflight = False


class FlushCancelWaitsForSaveThread(unittest.IsolatedAsyncioTestCase):
    async def test_loop_side_db_call_does_not_overlap_orphaned_save(self):
        root = Path(tempfile.mkdtemp())
        sess = root / "2026" / "1290_Test" / "11330_Qualifying"
        sess.mkdir(parents=True)
        (sess / "live.jsonl").write_text("")
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=root / "session.db"):
            p = SessionPreProcessor(sess, "Qualifying")
        db = _FakeDb()
        p._db = db
        p._output_buffer = [(1, "t", "{}")]

        task = asyncio.ensure_future(p._flush_buffer())
        while not db.entered.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        threading.Timer(0.3, db.release.set).start()
        try:
            await task
        except asyncio.CancelledError:
            pass
        async with p._db_lock:
            overlapped = db.inflight
        db.release.set()
        self.assertFalse(overlapped)


if __name__ == "__main__":
    unittest.main()
