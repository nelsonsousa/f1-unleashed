import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.database import SessionDatabase
from app.processing.session import SessionEngine


def _engine(preprocessor, db=None) -> SessionEngine:
    e = SessionEngine.__new__(SessionEngine)
    e._session_name = "2026/1290_Test/11330_Qualifying"
    e._preprocessor = preprocessor
    e._preprocess_error = None
    e._db = db
    e._duration = 0.0
    e._preprocess_done = asyncio.Event()
    e._baseline_ready = asyncio.Event()
    e._bg_tasks = set()
    e._broadcast = mock.AsyncMock()
    return e


def _fake_preprocessor(*, raises=None, failed=False):
    pp = mock.Mock()
    pp.run = mock.AsyncMock(side_effect=raises)
    pp.close = mock.Mock()
    pp.failed = failed
    return pp


def _broadcast_topics(engine) -> list[str]:
    return [c.args[0]["topic"] for c in engine._broadcast.call_args_list]


class PreprocessFailureSurfaced(unittest.IsolatedAsyncioTestCase):
    async def test_raised_build_error_is_surfaced_and_unblocks(self):
        e = _engine(_fake_preprocessor(raises=RuntimeError("boom")))
        await e._run_preprocess()
        self.assertEqual(e._preprocess_error, "boom")
        self.assertIn("error", _broadcast_topics(e))
        self.assertTrue(e._preprocess_done.is_set())

    async def test_swallowed_failure_is_still_surfaced(self):
        e = _engine(_fake_preprocessor(raises=None, failed=True))
        await e._run_preprocess()
        self.assertEqual(e._preprocess_error, "pre-processing failed")
        self.assertIn("error", _broadcast_topics(e))
        self.assertTrue(e._preprocess_done.is_set())

    async def test_successful_build_reports_no_error(self):
        db = SessionDatabase(Path(tempfile.mkdtemp()))
        db.open()
        db.save_messages([(300_000, "X", "{}")])
        try:
            e = _engine(_fake_preprocessor(raises=None, failed=False), db=db)
            await e._run_preprocess()
            self.assertIsNone(e._preprocess_error)
            self.assertNotIn("error", _broadcast_topics(e))
            self.assertTrue(e._preprocess_done.is_set())
            self.assertEqual(e._duration, 300.0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
