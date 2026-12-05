"""1086 capture lifecycle."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import live_capture as live_capture_module
from app.services.live_capture import CaptureStatus, LiveCaptureService

GENERATING = {"type": "timing", "topic": "ArchiveStatus", "data": {"Status": "Generating"}}
COMPLETE = {"type": "timing", "topic": "ArchiveStatus", "data": {"Status": "Complete"}}
ENDS = {"type": "timing", "topic": "SessionStatus", "data": {"Status": "Ends", "Started": "Finished"}}
HEARTBEAT = {"type": "timing", "topic": "Heartbeat", "data": {}}


class RecordingFakeClient:
    def __init__(self, queue):
        self.queue = queue
        self.message_count = 0
        self.is_alive = True
        self.is_connected = True
        self.session_live = True
        self.stopped = 0

    def start(self, loop):
        return self.queue

    def stop(self):
        self.stopped += 1


class CaptureBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.cache_path = root / "2031" / "03_Australian" / "Race"
        self.cache_path.mkdir(parents=True)
        self.queue = asyncio.Queue()
        self.client = RecordingFakeClient(self.queue)
        self.service = LiveCaptureService(cache_dir=str(root))
        self.service._start_audio = lambda *a, **k: None
        self.stop_weather = mock.Mock()
        self.stop_audio = mock.Mock()
        self.service._stop_weather_captures = self.stop_weather
        self.service._stop_audio = self.stop_audio
        p = mock.patch.object(live_capture_module, "F1SignalRClient",
                              lambda cache_path, timeout, is_race=None, scheduled_window=None: self.client)
        p.start()
        self.addCleanup(p.stop)
        self.marker = self.cache_path / ".live"
        self.task = None

    async def start_loop(self):
        self.service._captures["s"] = {
            "status": CaptureStatus.CONNECTING, "cache_path": self.cache_path,
            "message_count": 0, "error": None, "session_type": "race"}
        self.task = asyncio.create_task(self.service._capture_loop("s", self.cache_path))
        self.addAsyncCleanup(self.cancel)

    async def cancel(self):
        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await self.task
            except BaseException:
                pass

    async def until(self, condition, what, timeout=3.0):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            if condition():
                return
            await asyncio.sleep(0.02)
        self.fail(f"timed out waiting for: {what}")

    async def settle(self, seconds=0.4):
        await asyncio.sleep(seconds)


class GeneratingStartsTheMarker(CaptureBase):
    async def test_r33_ac2_marker_is_created_when_generating_is_seen(self):
        await self.start_loop()
        await self.settle()
        self.assertFalse(self.marker.exists(), "marker exists before ArchiveStatus said Generating")
        self.queue.put_nowait(GENERATING)
        await self.until(self.marker.exists, ".live to be created after Generating")

    async def test_ac7_late_start_generating_first_message_creates_the_marker_once(self):
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        self.queue.put_nowait(HEARTBEAT)
        await self.until(self.marker.exists, ".live to be created")
        first = self.marker.stat().st_mtime_ns
        self.queue.put_nowait(GENERATING)
        await self.settle()
        self.assertEqual(self.marker.stat().st_mtime_ns, first, "marker was rewritten by a repeated Generating")

    async def test_ac8_heartbeat_traffic_alone_never_creates_the_marker(self):
        await self.start_loop()
        for _ in range(3):
            self.queue.put_nowait(HEARTBEAT)
        await self.settle()
        self.assertFalse(self.marker.exists())

    async def test_ac1_complete_as_first_message_creates_no_marker_and_ends_the_capture(self):
        await self.start_loop()
        self.queue.put_nowait(COMPLETE)
        await self.until(lambda: self.task.done(), "capture to end on Complete")
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.client.stopped, 1)


class CompleteEndsTheCapture(CaptureBase):
    async def test_ac6_generating_then_complete_removes_marker_disconnects_and_stops_all(self):
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        await self.until(self.marker.exists, ".live to be created")
        self.queue.put_nowait(COMPLETE)
        await self.until(lambda: self.task.done(), "capture to end on Complete")
        self.assertFalse(self.marker.exists(), ".live survived Complete")
        self.assertGreaterEqual(self.client.stopped, 1, "SignalR was not disconnected")
        self.stop_weather.assert_called()
        self.stop_audio.assert_called()
        self.assertEqual(self.service._captures["s"]["status"], CaptureStatus.COMPLETED)

    async def test_d6_only_the_ended_sessions_marker_is_removed_stale_ones_stay(self):
        stale_dir = self.cache_path.parent / "Qualifying"
        stale_dir.mkdir()
        (stale_dir / ".live").touch()
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        await self.until(self.marker.exists, ".live to be created")
        self.queue.put_nowait(COMPLETE)
        await self.until(lambda: self.task.done(), "capture to end on Complete")
        self.assertFalse(self.marker.exists())
        self.assertTrue((stale_dir / ".live").exists(), "a stale marker of another session was removed")

    async def test_d3_sessionstatus_ends_alone_does_not_end_or_unmark(self):
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        await self.until(self.marker.exists, ".live to be created")
        self.queue.put_nowait(ENDS)
        await self.settle(0.6)
        self.assertFalse(self.task.done(), "SessionStatus Ends ended the capture")
        self.assertTrue(self.marker.exists(), "SessionStatus Ends removed .live")
        self.assertEqual(self.client.stopped, 0)
        self.queue.put_nowait(COMPLETE)
        await self.until(lambda: self.task.done(), "capture to end on Complete")
        self.assertFalse(self.marker.exists())

    async def test_d2_data_after_ends_is_still_consumed_until_complete(self):
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        self.queue.put_nowait(ENDS)
        self.queue.put_nowait({"type": "timing", "topic": "TimingData", "data": {}})
        await self.settle(0.6)
        self.assertTrue(self.queue.empty(), "messages after Ends were not consumed")
        self.assertFalse(self.task.done())

    async def test_ac8_cancelled_capture_does_not_remove_the_marker(self):
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        await self.until(self.marker.exists, ".live to be created")
        self.task.cancel()
        try:
            await self.task
        except BaseException:
            pass
        self.assertTrue(self.marker.exists(), "a crash/cancel without Complete must leave the marker")


if __name__ == "__main__":
    unittest.main()
