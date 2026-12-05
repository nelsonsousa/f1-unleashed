"""1086 followup coverage branches."""

import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from app.services import signalr_client as signalr_mod
from app.services.signalr_client import F1SignalRClient
from tests.test_1086_capture_lifecycle import CaptureBase, COMPLETE, GENERATING, HEARTBEAT
from tests.test_1086_followup_coverage_poller import PollerBase
from tests.test_1086_signalr_archive_status import Base, feed

NOW = datetime(2031, 3, 14, 14, 0, 0)


class UnrecognisedArchiveStatus(Base):
    def test_unrecognised_status_leaves_a_clean_end_flag_false(self):
        client = F1SignalRClient(cache_path=None, timeout=0)
        client._process_message("ArchiveStatus", {"Status": "Other"}, NOW)
        self.assertFalse(client._session_ended_cleanly)

    def test_unrecognised_status_does_not_clear_a_clean_end(self):
        client = F1SignalRClient(cache_path=None, timeout=0)
        client._process_message("ArchiveStatus", {"Status": "Complete"}, NOW)
        client._process_message("ArchiveStatus", {"Status": "Other"}, NOW)
        self.assertTrue(client._session_ended_cleanly)

    def test_generating_after_complete_clears_a_clean_end(self):
        client = F1SignalRClient(cache_path=None, timeout=0)
        client._process_message("ArchiveStatus", {"Status": "Complete"}, NOW)
        client._process_message("ArchiveStatus", {"Status": "Generating"}, NOW)
        self.assertFalse(client._session_ended_cleanly)


class ProbeRunsWithoutACache(Base):
    def test_probe_connection_loop_opens_no_output_file(self):
        client = F1SignalRClient(cache_path=None, timeout=0)
        with mock.patch.object(client, "_connect_and_serve", return_value="stopped") as serve, \
                mock.patch("builtins.open") as opened:
            client._is_running = True
            client._run_connection()
        serve.assert_called_once()
        opened.assert_not_called()
        self.assertIsNone(client._output_file)

    def test_recording_connection_loop_opens_live_jsonl(self):
        client = F1SignalRClient(cache_path=Path(self.tmp.name), timeout=0)
        with mock.patch.object(client, "_connect_and_serve", return_value="stopped"):
            client._is_running = True
            client._run_connection()
        self.assertTrue((Path(self.tmp.name) / "live.jsonl").exists())
        client._finalize_capture()


class RepeatedArchiveStatus(Base):
    def make(self):
        client = F1SignalRClient(cache_path=None, timeout=0, keep_alive=True)
        client._is_running = True
        return client

    def transitions(self, logs):
        return [line for line in logs.output if "ArchiveStatus" in line and "->" in line]

    def test_same_status_twice_logs_the_transition_once(self):
        client = self.make()
        with self.assertLogs(signalr_mod.logger, level="INFO") as logs:
            feed(client, "Generating")
            feed(client, "Generating")
        self.assertEqual(len(self.transitions(logs)), 1)
        self.assertEqual(client.archive_status, "Generating")

    def test_changed_status_logs_each_transition(self):
        client = self.make()
        with self.assertLogs(signalr_mod.logger, level="INFO") as logs:
            feed(client, "Generating")
            feed(client, "Complete")
        self.assertEqual(len(self.transitions(logs)), 2)
        self.assertEqual(client.archive_status, "Complete")


class ShortArchiveStatusFrame(Base):
    def test_archive_status_frame_without_payload_is_passed_on_when_gate_is_new(self):
        client = F1SignalRClient(cache_path=None, timeout=0)
        client._gate = "new"
        client._on_message = mock.Mock()
        frame = ["ArchiveStatus"]
        client._on_feed(frame)
        client._on_message.assert_called_once_with(frame)
        self.assertIsNone(client.archive_status)

    def test_archive_status_frame_without_payload_is_dropped_when_gate_is_closed(self):
        client = F1SignalRClient(cache_path=None, timeout=0)
        client._gate = None
        client._on_message = mock.Mock()
        client._on_feed(["ArchiveStatus"])
        client._on_message.assert_not_called()
        self.assertIsNone(client.archive_status)


class ArchiveCompleteAccessor(CaptureBase):
    async def test_archive_complete_is_false_before_any_complete(self):
        self.assertFalse(self.service.archive_complete())
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        self.queue.put_nowait(HEARTBEAT)
        await self.until(self.marker.exists, ".live to be created")
        self.assertFalse(self.service.archive_complete())

    async def test_archive_complete_is_true_after_complete_ends_the_capture(self):
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        self.queue.put_nowait(COMPLETE)
        await self.until(lambda: self.task.done(), "capture to end on Complete")
        self.assertTrue(self.service.archive_complete())


class CaptureStartFailure(PollerBase):
    async def test_a_start_that_raises_reports_capture_not_started(self):
        self.generating()
        with mock.patch.object(self.sp, "_start_capture", mock.AsyncMock(side_effect=RuntimeError("boom"))):
            result = await self.sp.check_now()
        self.assertFalse(result["capturing"])
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "capture could not be started")


class StartQueue(unittest.IsolatedAsyncioTestCase):
    async def test_probe_start_returns_no_queue_and_recorder_start_returns_one(self):
        import asyncio
        import tempfile
        probe = F1SignalRClient(cache_path=None, timeout=0)
        recorder = F1SignalRClient(cache_path=Path(tempfile.gettempdir()), timeout=0)
        for client in (probe, recorder):
            client._run_connection = lambda: None
        self.assertIsNone(probe.start(asyncio.get_running_loop()))
        self.assertIsInstance(recorder.start(asyncio.get_running_loop()), asyncio.Queue)
