"""Live capture start live refusal."""
import asyncio
import tempfile
import unittest
from pathlib import Path

from app.services.live_capture import LiveCaptureService


class StartLiveRefusal(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.service = LiveCaptureService(cache_dir=self._tmpdir.name)

    async def test_refusal_returns_existing_sid_with_started_false(self):
        active_sid = "already-active-sid"
        never_finishes = asyncio.get_event_loop().create_future()
        self.addCleanup(never_finishes.cancel)
        task = asyncio.ensure_future(self._wrap(never_finishes))
        self.addCleanup(task.cancel)
        self.service._tasks[active_sid] = task

        result = await self.service.start_live(
            year=2026, cache_key="2026-01-01_Test-GP", session_type="Race",
        )

        self.assertEqual(
            result, (active_sid, False),
            "refusal must return (existing_sid, started=False), distinguishable "
            "from a real start -- a caller that unpacks (sid, started) and only "
            "adopts new bookkeeping when started is True must never mistake this "
            "for success")
        self.assertEqual(list(self.service._tasks.keys()), [active_sid])
        self.assertEqual(self.service._captures, {})

    async def _wrap(self, future):
        await future

    async def test_start_succeeds_when_no_capture_is_active(self):
        session_id, started = await self.service.start_live(
            year=2026, cache_key="2026-01-01_Test-GP", session_type="Race",
            session_name="Race",
        )
        self.addCleanup(self.service._tasks[session_id].cancel)

        self.assertTrue(started)
        self.assertIn(session_id, self.service._captures)
        self.assertIn(session_id, self.service._tasks)


if __name__ == "__main__":
    unittest.main()
