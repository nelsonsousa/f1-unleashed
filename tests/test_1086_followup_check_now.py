"""1086 followup check now."""

import unittest
from datetime import datetime, timedelta
from unittest import mock

from tests.test_1086_poller_lifecycle import calendar_race, load_fresh_poller

AWAITING = "Connected (awaiting session start)"
LIVE = "LIVE"


class FakeListener:
    def __init__(self, status="Complete", connected=True, alive=True, session_info=None):
        self.archive_status = status
        self.is_connected = connected
        self.is_alive = alive
        self.session_info = session_info
        self.stop_calls = 0

    def stop(self):
        self.stop_calls += 1


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sp = load_fresh_poller()
        self.real_probe = self.sp.probe_archive
        self.probe = self._patch(self.sp, "probe_archive",
                                 mock.AsyncMock(return_value={"status": "Complete", "session_info": None}))
        self.client_cls = self._patch(self.sp, "F1SignalRClient", mock.MagicMock())
        self.start_live = self._patch(self.sp.live_capture, "start_live",
                                      mock.AsyncMock(return_value=("abc12345", True)))
        self._patch(self.sp, "calendar_sessions", lambda now: [calendar_race(
            start=now + timedelta(minutes=30), end=now + timedelta(minutes=150))])
        self.set_signalr(False, False)
        self.now = datetime(2031, 3, 14, 13, 30)

    def _patch(self, target, name, new):
        p = mock.patch.object(target, name, new)
        started = p.start()
        self.addCleanup(p.stop)
        return started

    def set_signalr(self, connected, session_live):
        self._patch(self.sp.live_capture, "signalr_state",
                    mock.Mock(return_value={"connected": connected, "session_live": session_live}))

    def assert_no_probe(self):
        self.probe.assert_not_awaited()
        self.client_cls.assert_not_called()
        self.start_live.assert_not_awaited()


class CheckNowWithAConnectedListener(Base):
    async def test_f1_connected_listener_complete_is_reported_without_probing(self):
        listener = FakeListener("Complete")
        self.sp.listener[0] = listener
        result = await self.sp.check_now(self.now)
        self.assert_no_probe()
        self.assertEqual(result["status"], AWAITING)
        self.assertFalse(result["capturing"])

    async def test_f1_listener_is_neither_stopped_nor_replaced(self):
        listener = FakeListener("Complete")
        self.sp.listener[0] = listener
        await self.sp.check_now(self.now)
        self.assertEqual(listener.stop_calls, 0, "Check now stopped the keepAlive listener")
        self.assertIs(self.sp.listener[0], listener, "Check now replaced the keepAlive listener")
        self.assertEqual(self.sp.connection_status(), AWAITING)

    async def test_f1_real_probe_path_does_not_stop_the_listener(self):
        """F1 real probe path does not stop the listener."""
        listener = FakeListener("Complete")
        self.sp.listener[0] = listener
        self.sp.probe_archive = self.real_probe
        await self.sp.check_now(self.now)
        self.assertEqual(listener.stop_calls, 0, "Check now stopped the keepAlive listener")
        self.assertIs(self.sp.listener[0], listener)
        self.client_cls.assert_not_called()

    async def test_f1_connected_listener_generating_reports_live_without_probing(self):
        listener = FakeListener("Generating", session_info={"Name": "Race"})
        self.sp.listener[0] = listener
        result = await self.sp.check_now(self.now)
        self.assert_no_probe()
        self.assertEqual(result["status"], LIVE)
        self.assertIs(self.sp.listener[0], listener)
        self.assertEqual(listener.stop_calls, 0)

    async def test_f1_repeated_check_now_still_leaves_the_same_listener(self):
        listener = FakeListener("Complete")
        self.sp.listener[0] = listener
        for _ in range(3):
            await self.sp.check_now(self.now)
        self.assert_no_probe()
        self.assertIs(self.sp.listener[0], listener)
        self.assertEqual(listener.stop_calls, 0)


class CheckNowWithALiveOrConnectedDataClient(Base):
    async def test_f1_session_live_reports_live_without_probing(self):
        self.set_signalr(True, True)
        result = await self.sp.check_now(self.now)
        self.assert_no_probe()
        self.assertEqual(result["status"], LIVE)

    async def test_f1_data_client_connected_awaiting_reports_awaiting_without_probing(self):
        self.set_signalr(True, False)
        result = await self.sp.check_now(self.now)
        self.assert_no_probe()
        self.assertEqual(result["status"], AWAITING)

    async def test_f1_active_capture_with_live_session_reports_live_without_probing(self):
        self.set_signalr(True, True)
        self.sp.active_capture.update({"session_id": "abc12345", "info": {"key": "k"}})
        result = await self.sp.check_now(self.now)
        self.assert_no_probe()
        self.assertEqual(result["status"], LIVE)


class CheckNowStillProbesWhenNothingIsConnected(Base):
    """Check now still probes when nothing is connected."""

    async def test_f1_no_listener_and_nothing_connected_still_probes_once(self):
        result = await self.sp.check_now(self.now)
        self.probe.assert_awaited_once()
        self.assertFalse(result["capturing"])

    async def test_f1_a_listener_that_is_not_connected_does_not_block_the_probe(self):
        self.sp.listener[0] = FakeListener("Complete", connected=False)
        self.assertIsNone(self.sp.connection_status())
        await self.sp.check_now(self.now)
        self.probe.assert_awaited_once()

    async def test_f1_a_dead_listener_does_not_block_the_probe(self):
        self.sp.listener[0] = FakeListener("Complete", connected=True, alive=False)
        self.assertIsNone(self.sp.connection_status())
        await self.sp.check_now(self.now)
        self.probe.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
