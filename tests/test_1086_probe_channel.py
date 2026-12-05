"""1086 probe channel."""

import unittest
from datetime import timedelta
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app
from app.services import session_poller as sp
from app.services import signalr_client as sc
from tests.test_1086_poller_lifecycle import (
    GENERATING, START, Env, load_fresh_poller)


class ProbeChannel(Env):
    INSIDE = START - timedelta(minutes=30)

    def set_probe_state(self, status, info=None, connected=True):
        self.patch(self.sp, "probe_state",
                   mock.Mock(return_value={"status": status, "session_info": info, "connected": connected}))

    async def test_ac6_probe_complete_stops_the_running_capture_and_clears_it(self):
        self.sp.active_capture.update({"session_id": "sid", "info": {"key": "k"}})
        self.patch(self.sp.live_capture, "get_status", mock.Mock(return_value={"status": "capturing"}))
        self.patch(self.sp.live_capture, "archive_complete", mock.Mock(return_value=False))
        stop = self.patch(self.sp.live_capture, "stop", mock.AsyncMock())
        self.set_probe_state("Complete")
        await self.sp.tick(self.INSIDE)
        stop.assert_awaited_once_with("sid")
        self.assertIsNone(self.sp.active_capture["session_id"])

    async def test_ac6_probe_generating_leaves_the_running_capture_alone(self):
        self.sp.active_capture.update({"session_id": "sid", "info": {"key": "k"}})
        self.patch(self.sp.live_capture, "get_status", mock.Mock(return_value={"status": "capturing"}))
        self.patch(self.sp.live_capture, "archive_complete", mock.Mock(return_value=False))
        stop = self.patch(self.sp.live_capture, "stop", mock.AsyncMock())
        self.set_probe_state("Generating", GENERATING["session_info"])
        await self.sp.tick(self.INSIDE)
        stop.assert_not_awaited()
        self.assertEqual(self.sp.active_capture["session_id"], "sid")

    async def test_ac6_data_client_complete_also_stops_the_capture(self):
        self.sp.active_capture.update({"session_id": "sid", "info": {"key": "k"}})
        self.patch(self.sp.live_capture, "get_status", mock.Mock(return_value={"status": "completed"}))
        self.patch(self.sp.live_capture, "archive_complete", mock.Mock(return_value=True))
        stop = self.patch(self.sp.live_capture, "stop", mock.AsyncMock())
        await self.sp.tick(self.INSIDE)
        stop.assert_awaited_once_with("sid")
        self.assertIsNone(self.sp.active_capture["session_id"])

    async def test_r23_probe_flip_to_generating_starts_recording_without_a_new_probe(self):
        self.set_probe_state("Generating", GENERATING["session_info"])
        await self.sp.tick(self.INSIDE)
        self.probe.assert_not_awaited()
        self.start_live.assert_awaited_once()
        self.assert_folder_resolved_from_session_info()

    async def test_r21_connected_probe_awaiting_the_session_does_not_probe_again(self):
        await self.sp.tick(self.INSIDE)
        self.probe.reset_mock()
        self.set_probe_state("Complete")
        await self.sp.tick(self.INSIDE + timedelta(minutes=16))
        self.probe.assert_not_awaited()
        self.start_live.assert_not_awaited()

    async def test_listener_is_released_when_the_window_has_closed(self):
        await self.sp.tick(self.INSIDE)
        self.set_probe_state("Complete")
        stop = self.patch(self.sp, "_stop_listener", mock.AsyncMock())
        await self.sp.tick(START + timedelta(hours=6))
        stop.assert_awaited_once()

    async def test_dropped_listener_is_replaced_by_the_scheduled_check(self):
        await self.sp.tick(self.INSIDE)
        self.probe.reset_mock()
        self.patch(self.sp, "probe_state", mock.Mock(return_value=None))
        await self.sp.tick(self.INSIDE + timedelta(minutes=15))
        self.assertEqual(self.probe.await_count, 1)


class FakeClient:
    instances = []

    def __init__(self, cache_path=None, timeout=0, keep_alive=False):
        self.keep_alive = keep_alive
        self.archive_status = None
        self.session_info = None
        self.is_alive = True
        self.is_connected = True
        self.stopped = 0
        FakeClient.script(self)
        FakeClient.instances.append(self)

    def start(self, loop):
        return None

    def stop(self):
        self.stopped += 1
        self.is_alive = False

    script = staticmethod(lambda c: None)


class ProbeArchiveGlue(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FakeClient.instances = []
        self.sp = load_fresh_poller()
        p = mock.patch.object(self.sp, "F1SignalRClient", FakeClient)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(self.sp, "PROBE_WAIT_S", 0.5)
        p.start()
        self.addCleanup(p.stop)

    def scripted(self, status, info=None):
        def script(client):
            client.archive_status = status
            client.session_info = info
        FakeClient.script = staticmethod(script)

    async def test_complete_without_keep_alive_disconnects(self):
        self.scripted("Complete")
        result = await self.sp.probe_archive(False)
        self.assertEqual(result, {"status": "Complete", "session_info": None})
        self.assertEqual(FakeClient.instances[0].stopped, 1)
        self.assertIsNone(self.sp.probe_state())

    async def test_complete_with_keep_alive_stays_connected_as_the_listener(self):
        self.scripted("Complete")
        result = await self.sp.probe_archive(True)
        self.assertEqual(result["status"], "Complete")
        self.assertEqual(FakeClient.instances[0].stopped, 0)
        self.assertEqual(self.sp.probe_state()["status"], "Complete")

    async def test_generating_returns_the_session_info(self):
        self.scripted("Generating", GENERATING["session_info"])
        result = await self.sp.probe_archive(False)
        self.assertEqual(result["status"], "Generating")
        self.assertEqual(result["session_info"], GENERATING["session_info"])

    async def test_unreachable_reports_none_and_disconnects(self):
        self.scripted(None)
        FakeClient.script = staticmethod(lambda c: setattr(c, "is_alive", False))
        result = await self.sp.probe_archive(True)
        self.assertEqual(result, {"status": None, "session_info": None})
        self.assertIsNone(self.sp.probe_state())

    async def test_a_new_probe_replaces_the_previous_listener(self):
        self.scripted("Complete")
        await self.sp.probe_archive(True)
        await self.sp.probe_archive(True)
        self.assertEqual(FakeClient.instances[0].stopped, 1)


class ConnectionStatusEndpoint(unittest.TestCase):
    def test_endpoint_returns_the_status(self):
        with mock.patch.object(sp, "connection_status", return_value="LIVE"):
            r = TestClient(app).get("/api/v1/schedule/connection-status")
        self.assertEqual(r.json(), {"status": "LIVE"})

    def test_endpoint_returns_null_outside_the_window(self):
        with mock.patch.object(sp, "connection_status", return_value=None):
            r = TestClient(app).get("/api/v1/schedule/connection-status")
        self.assertEqual(r.json(), {"status": None})

    def test_listener_alone_counts_as_connected_awaiting(self):
        with mock.patch.object(sp.live_capture, "signalr_state",
                               return_value={"connected": False, "session_live": False}), \
                mock.patch.object(sp, "probe_state",
                                  return_value={"status": "Complete", "session_info": None, "connected": True}):
            self.assertEqual(sp.connection_status(), "Connected (awaiting session start)")


class HeartbeatConstants(unittest.TestCase):
    def test_constants(self):
        self.assertEqual((sc.HEARTBEAT_CHECK_S, sc.HEARTBEAT_TIMEOUT_S), (15, 45))


if __name__ == "__main__":
    unittest.main()
