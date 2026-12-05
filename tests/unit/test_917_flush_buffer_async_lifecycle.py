import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor, _log_flush_task_exception


def _make_session(root: Path) -> Path:
    sess = root / "2026" / "1290_Test" / "11330_Qualifying"
    sess.mkdir(parents=True)
    (sess / "live.jsonl").write_text("")
    return sess


class LogFlushTaskException(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_task_is_ignored(self):
        async def _sleep_forever():
            await asyncio.sleep(10)

        task = asyncio.create_task(_sleep_forever())
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        _log_flush_task_exception(task)

    async def test_real_exception_is_logged(self):
        async def _boom():
            raise RuntimeError("db write failed")

        task = asyncio.create_task(_boom())
        with self.assertRaises(RuntimeError):
            await task

        with self.assertLogs("app.processing.preprocessor", level="ERROR") as log:
            _log_flush_task_exception(task)
        self.assertTrue(any("buffer flush task failed" in m for m in log.output))


class FinallyAwaitsPendingCaughtUpFlushTask(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.sess = _make_session(self.root)

    def _proc(self) -> SessionPreProcessor:
        with mock.patch("app.processing.database.transient_db_path",
                        return_value=self.root / "session.db"):
            return SessionPreProcessor(self.sess, "Qualifying")

    async def test_pending_flush_task_is_awaited_before_run_raises(self):
        p = self._proc()
        try:
            flush_started = asyncio.Event()
            flush_finished = asyncio.Event()

            async def _slow_flush():
                flush_started.set()
                await asyncio.sleep(0.05)
                flush_finished.set()

            p._flush_buffer = _slow_flush

            async def _fake_read_jsonl(*args, on_caught_up=None, **kwargs):
                if on_caught_up:
                    on_caught_up()
                await asyncio.sleep(0)
                raise RuntimeError("stream broke after catching up")
                yield

            with mock.patch("app.processing.preprocessor.read_jsonl", _fake_read_jsonl):
                with self.assertRaises(RuntimeError):
                    await p.run(tail_follow=True)

            self.assertTrue(flush_started.is_set())
            self.assertTrue(flush_finished.is_set())
            self.assertIsNotNone(p._caught_up_flush_task)
            self.assertTrue(p._caught_up_flush_task.done())
        finally:
            p._db.close()

    async def test_pending_flush_task_exception_is_swallowed_in_finally(self):
        p = self._proc()
        try:
            async def _failing_flush():
                await asyncio.sleep(0.01)
                raise ValueError("boom in flush")

            p._flush_buffer = _failing_flush

            async def _fake_read_jsonl(*args, on_caught_up=None, **kwargs):
                if on_caught_up:
                    on_caught_up()
                await asyncio.sleep(0)
                raise RuntimeError("stream broke after catching up")
                yield

            with mock.patch("app.processing.preprocessor.read_jsonl", _fake_read_jsonl):
                with self.assertLogs("app.processing.preprocessor", level="ERROR") as log:
                    with self.assertRaises(RuntimeError):
                        await p.run(tail_follow=True)
                self.assertTrue(any("buffer flush task failed" in m for m in log.output))

            self.assertIsNotNone(p._caught_up_flush_task)
            self.assertTrue(p._caught_up_flush_task.done())
        finally:
            p._db.close()


if __name__ == "__main__":
    unittest.main()
