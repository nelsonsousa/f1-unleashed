import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import main
from app.services import live_capture
from app.services.live_capture import LiveCaptureService
from tests.test_977_audio_stops_post_finalised import (
    MIN,
    STYPE,
    URL,
    Base,
    session_info,
    status,
    timing,
)


class GraceStopFailureDoesNotEndTheCapture(Base):

    async def test_ac2_no_active_capture_identity_never_stops_the_capture(self):
        self.svc.start_live = mock.AsyncMock(return_value=(None, False))
        task = await self.begin()
        self.simulate_audio_running()
        main._active_live_capture.update(
            {"session_id": None, "event_name": None, "session_type": None})
        await self.start_monitor()
        await self.send(status("Finalised"))
        await self.clock.advance(15 * MIN)
        self.capture_stop.assert_not_awaited()
        self.assertFalse(task.done())
        self.assertFalse(self.monitor_task.done())


class NoAudioStartAfterFinalisedOrEnds(unittest.TestCase):

    def _svc(self, tmp):
        svc = LiveCaptureService(cache_dir=tmp)
        svc._stop_audio = mock.Mock()
        return svc

    def test_ac5_start_audio_is_refused_after_finalised(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._svc(tmp)
            svc._finalised_seen = True
            with mock.patch.object(live_capture.subprocess, "Popen") as popen:
                svc._start_audio("https://example.test/a.m3u8", Path(tmp))
            popen.assert_not_called()
            svc._stop_audio.assert_not_called()
            self.assertIsNone(svc._audio_process)

    def test_ac5_start_audio_is_refused_after_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = self._svc(tmp)
            svc._ends_seen = True
            with mock.patch.object(live_capture.subprocess, "Popen") as popen:
                svc._start_audio("https://example.test/a.m3u8", Path(tmp))
            popen.assert_not_called()
            svc._stop_audio.assert_not_called()
            self.assertIsNone(svc._audio_process)


