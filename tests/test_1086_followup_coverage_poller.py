"""1086 followup coverage poller."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from tests.test_1086_capture_lifecycle import CaptureBase, COMPLETE, GENERATING, HEARTBEAT
from tests.test_1086_poller_lifecycle import SESSION_INFO, load_fresh_poller


def odd_status(value):
    return {"type": "timing", "topic": "ArchiveStatus", "data": {"Status": value}}


class PollerBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sp = load_fresh_poller()
        self.calls = []

        def folder(*args, **kwargs):
            self.calls.append((args, kwargs))
            return {"cache_key": "Melbourne_2031-03-14", "event_name": "Australian Grand Prix",
                    "session": "Race"}

        self.start_live = self._patch(self.sp.live_capture, "start_live",
                                      mock.AsyncMock(return_value=("abc12345", True)))
        self._patch(self.sp.event_key_service, "ensure_live_event_folder", folder)
        self._patch(self.sp.live_capture, "signalr_state",
                    mock.Mock(return_value={"connected": False, "session_live": False}))
        self._patch(self.sp, "CONNECT_WAIT_S", 0)
        self.probe = self._patch(self.sp, "probe_archive", mock.AsyncMock())

    def _patch(self, target, name, new):
        p = mock.patch.object(target, name, new)
        started = p.start()
        self.addCleanup(p.stop)
        return started

    def generating(self, **overrides):
        info = {**SESSION_INFO, **overrides}
        self.probe.return_value = {"status": "Generating", "session_info": info}

    def assert_dated_by_call_time(self):
        self.assertEqual(len(self.calls), 1)
        moment = self.calls[0][1]["now"]
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        self.assertLess(abs(datetime.now(timezone.utc) - moment), timedelta(minutes=2))


class UnusableStartDate(PollerBase):
    async def test_unparsable_start_date_still_records_dated_by_call_time(self):
        self.generating(StartDate="not-a-date")
        result = await self.sp.check_now()
        self.start_live.assert_awaited_once()
        self.assertTrue(result["capturing"])
        self.assert_dated_by_call_time()

    async def test_missing_start_date_still_records_dated_by_call_time(self):
        info = {k: v for k, v in SESSION_INFO.items() if k != "StartDate"}
        self.probe.return_value = {"status": "Generating", "session_info": info}
        result = await self.sp.check_now()
        self.assertTrue(result["capturing"])
        self.assert_dated_by_call_time()

    async def test_unparsable_gmt_offset_still_records_dated_by_call_time(self):
        self.generating(GmtOffset="eleven")
        result = await self.sp.check_now()
        self.assertTrue(result["capturing"])
        self.assert_dated_by_call_time()

    async def test_non_string_gmt_offset_does_not_raise_and_still_records(self):
        """Non string gmt offset does not raise and still records."""
        self.generating(GmtOffset=11)
        result = await self.sp.check_now()
        self.start_live.assert_awaited_once()
        self.assertTrue(result["capturing"])
        self.assert_dated_by_call_time()

    async def test_valid_start_date_is_not_replaced_by_call_time(self):
        self.generating()
        await self.sp.check_now()
        moment = self.calls[0][1]["now"]
        self.assertEqual(moment.astimezone(timezone.utc).date().isoformat(), "2031-03-14")


class FolderOrListenerFailures(PollerBase):
    async def test_unresolvable_folder_starts_nothing_and_reports_it(self):
        self.generating()
        self._patch(self.sp.event_key_service, "ensure_live_event_folder", lambda *a, **k: None)
        result = await self.sp.check_now()
        self.start_live.assert_not_awaited()
        self.assertFalse(result["capturing"])
        self.assertIsNone(self.sp.active_capture["session_id"])

    async def test_generating_without_session_info_starts_nothing(self):
        self.probe.return_value = {"status": "Generating", "session_info": None}
        result = await self.sp.check_now()
        self.start_live.assert_not_awaited()
        self.assertFalse(result["capturing"])

    async def test_probe_that_raises_reports_unreachable_and_starts_nothing(self):
        self.probe.side_effect = RuntimeError("hub down")
        result = await self.sp.check_now()
        self.start_live.assert_not_awaited()
        self.assertFalse(result["capturing"])

    async def test_a_listener_that_fails_to_stop_is_forgotten_not_raised(self):
        listener = mock.Mock(is_alive=True, is_connected=True, archive_status="Complete", session_info=None)
        listener.stop.side_effect = RuntimeError("socket gone")
        self.sp.listener[0] = listener
        await self.sp._stop_listener()
        listener.stop.assert_called_once()
        self.assertIsNone(self.sp.listener[0])

    async def test_ended_capture_with_a_failing_stop_is_still_cleared(self):
        self._patch(self.sp.live_capture, "stop", mock.AsyncMock(side_effect=RuntimeError("stop failed")))
        self.sp.active_capture.update({"session_id": "abc12345", "info": {"key": "k"}})
        await self.sp._end_capture("abc12345", datetime(2031, 3, 14, 13, 0))
        self.assertIsNone(self.sp.active_capture["session_id"])
        self.assertIsNone(self.sp.listener[0])


class UnknownArchiveStatusValue(CaptureBase):
    async def test_a_status_that_is_neither_generating_nor_complete_changes_nothing(self):
        await self.start_loop()
        self.queue.put_nowait(odd_status("Starting"))
        self.queue.put_nowait(HEARTBEAT)
        await self.settle()
        self.assertFalse(self.marker.exists(), "an unknown ArchiveStatus created the marker")
        self.assertFalse(self.task.done(), "an unknown ArchiveStatus ended the capture")

    async def test_unknown_status_in_the_middle_of_a_session_keeps_the_marker_and_the_capture(self):
        await self.start_loop()
        self.queue.put_nowait(GENERATING)
        await self.until(self.marker.exists, ".live to be created")
        self.queue.put_nowait(odd_status("Starting"))
        await self.settle()
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.task.done())
        self.queue.put_nowait(COMPLETE)
        await self.until(lambda: self.task.done(), "capture to end on Complete")
        self.assertFalse(self.marker.exists())


if __name__ == "__main__":
    unittest.main()
