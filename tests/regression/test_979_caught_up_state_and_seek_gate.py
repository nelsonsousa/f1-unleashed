import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.integration import test_RxwUB86b_live_reference_clock as base
from tests.regression import test_979_seek_does_not_arm_reference_during_backlog as red
from app.services import live_capture as live_capture_module
from app.services.live_capture import CaptureStatus, LiveCaptureService


class RealServiceCaughtUpState(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "2026" / "2026-09-06_Monza" / "Practice1"
        self.path.mkdir(parents=True)
        self.service = LiveCaptureService(cache_dir=self._tmp.name)

    def test_path_with_no_state_counts_as_caught_up(self):
        self.assertTrue(self.service.is_caught_up(self.path))

    def test_replaying_path_is_not_caught_up(self):
        self.service._mark_replaying(self.path)
        self.assertFalse(self.service.is_caught_up(self.path))

    def test_other_path_is_unaffected_by_a_replaying_path(self):
        self.service._mark_replaying(self.path)
        self.assertTrue(self.service.is_caught_up(self.path.parent / "Practice2"))

    def test_caught_up_callback_restores_flag_and_bumps_generation(self):
        self.service._mark_replaying(self.path)
        before = self.service.caught_up_generation(self.path)
        self.service._caught_up_callback(self.path)()
        self.assertTrue(self.service.is_caught_up(self.path))
        self.assertEqual(self.service.caught_up_generation(self.path), before + 1)

    def test_relative_and_resolved_path_give_the_same_answer(self):
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self._tmp.name)
        relative = Path("2026") / "2026-09-06_Monza" / "Practice1"
        self.service._mark_replaying(relative)
        self.assertFalse(self.service.is_caught_up(self.path.resolve()))
        self.assertFalse(self.service.is_caught_up(relative))


class _RecordingPreProcessor:
    seen = []
    started = None
    service = None

    def __init__(self, session_path, session_type, *, scheduled_start_utc=None):
        self.session_path = session_path

    async def run(self, tail_follow=False, on_caught_up=None, **kwargs):
        type(self).seen.append((tail_follow, type(self).service.is_caught_up(self.session_path)))
        if type(self).started is not None:
            type(self).started.set()

    async def stop(self):
        return None

    def close(self):
        return None


class CaptureLoopMarksReplaying(unittest.IsolatedAsyncioTestCase):
    """Capture loop marks replaying."""

    async def _run(self, messages):
        root = Path(tempfile.mkdtemp())
        cache_path = root / "2026" / "2026-09-06_Monza" / "Practice1"
        cache_path.mkdir(parents=True)
        (cache_path / "live.jsonl").write_text(json.dumps(
            {"Type": "SessionInfo", "DateTime": "2026-09-04T10:17:00.000Z", "Json": {}}) + "\n")
        service = LiveCaptureService(cache_dir=str(root))
        service._start_audio = lambda *a, **k: None
        service._captures["s"] = {"status": CaptureStatus.CONNECTING, "cache_path": cache_path,
                                  "message_count": 0, "error": None, "session_type": "practice"}
        queue = asyncio.Queue()
        for m in messages:
            queue.put_nowait(m)
        queue.put_nowait({"type": "status", "status": "disconnected"})
        _RecordingPreProcessor.seen = []
        _RecordingPreProcessor.started = asyncio.Event()
        _RecordingPreProcessor.service = service
        self.assertTrue(service.is_caught_up(cache_path))
        with mock.patch.object(live_capture_module, "F1SignalRClient",
                               lambda cache_path, timeout, is_race=None, scheduled_window=None: base._FakeClient(queue)), \
                mock.patch.object(live_capture_module, "SessionPreProcessor", _RecordingPreProcessor):
            async with asyncio.timeout(5.0):
                await service._capture_loop("s", cache_path)
        return service, cache_path

    async def test_session_info_start_site_marks_replaying(self):
        service, path = await self._run([{"type": "timing", "topic": "SessionInfo", "data": {}}])
        async with asyncio.timeout(5.0):
            await _RecordingPreProcessor.started.wait()
        self.assertEqual(_RecordingPreProcessor.seen, [(True, False)])
        self.assertFalse(service.is_caught_up(path))

    async def test_fallback_start_site_marks_replaying(self):
        service, path = await self._run([{"type": "timing", "topic": "Heartbeat", "data": {}}])
        async with asyncio.timeout(5.0):
            await _RecordingPreProcessor.started.wait()
        self.assertEqual(_RecordingPreProcessor.seen, [(True, False)])
        self.assertFalse(service.is_caught_up(path))


class SeekGateOnCaptureAttachment(red._Harness):
    """Seek gate on capture attachment."""

    def test_unattached_engine_arms_even_when_capture_reports_not_caught_up(self):
        self.live_with_armed_reference()
        self.engine._capture_attached = False
        self.capture.caught_up = False
        self.seek_to_live_edge()
        self.assertIsNotNone(self.engine._ref_arm_rowid)

    def test_attached_engine_not_caught_up_does_not_arm(self):
        self.live_with_armed_reference()
        self.engine._capture_attached = True
        self.capture.caught_up = False
        self.seek_to_live_edge()
        self.assertIsNone(self.engine._ref_arm_rowid)

    def test_attached_engine_caught_up_arms(self):
        self.live_with_armed_reference()
        self.engine._capture_attached = True
        self.capture.caught_up = True
        self.seek_to_live_edge()
        self.assertIsNotNone(self.engine._ref_arm_rowid)


if __name__ == "__main__":
    unittest.main()
