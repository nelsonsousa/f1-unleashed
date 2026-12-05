"""1086 followup coverage poller tick."""

import unittest
from datetime import datetime, timedelta
from unittest import mock

from tests.test_1086_poller_lifecycle import SESSION_INFO, calendar_race, load_fresh_poller

NOW = datetime(2031, 3, 14, 13, 30)


class InPollingWindow(unittest.TestCase):
    def setUp(self):
        self.sp = load_fresh_poller()

    def session(self, start, hours=2):
        return calendar_race(start=start, end=start + timedelta(hours=hours))

    def test_a_session_inside_its_window_is_in_the_window(self):
        self.assertTrue(self.sp.in_polling_window(NOW, [self.session(NOW + timedelta(minutes=30))]))

    def test_a_session_far_in_the_future_is_not(self):
        self.assertFalse(self.sp.in_polling_window(NOW, [self.session(NOW + timedelta(days=1))]))

    def test_a_session_that_ended_long_ago_is_not(self):
        self.assertFalse(self.sp.in_polling_window(NOW, [self.session(NOW - timedelta(days=1))]))

    def test_a_far_session_does_not_hide_a_near_one(self):
        sessions = [self.session(NOW + timedelta(days=1)), self.session(NOW - timedelta(minutes=10))]
        self.assertTrue(self.sp.in_polling_window(NOW, sessions))

    def test_no_sessions_is_not_in_the_window(self):
        self.assertFalse(self.sp.in_polling_window(NOW, []))

    def test_window_opens_one_hour_before_the_start(self):
        start = NOW + timedelta(hours=1)
        self.assertTrue(self.sp.in_polling_window(NOW, [self.session(start)]))
        self.assertFalse(self.sp.in_polling_window(NOW - timedelta(seconds=1), [self.session(start)]))


class InsideWindowLookupFailure(unittest.IsolatedAsyncioTestCase):
    async def test_a_calendar_failure_counts_as_outside_the_window(self):
        sp = load_fresh_poller()
        with mock.patch.object(sp, "calendar_sessions", side_effect=RuntimeError("calendar down")):
            self.assertFalse(await sp._inside_window(NOW))


class FakeProbeClient:
    """Fake probe client."""

    instances = []

    def __init__(self, status, session_info=None, alive=True, **kwargs):
        self.kwargs = kwargs
        self.archive_status = status
        self.session_info = session_info
        self.is_alive = alive
        self.stopped = 0
        self.started = 0

    def start(self, loop):
        self.started += 1

    def stop(self):
        self.stopped += 1


class ProbeArchiveResult(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sp = load_fresh_poller()
        p = mock.patch.object(self.sp, "PROBE_WAIT_S", 0.5)
        p.start()
        self.addCleanup(p.stop)

    async def probe(self, client, keep_alive):
        with mock.patch.object(self.sp, "F1SignalRClient", lambda **kw: client):
            return await self.sp.probe_archive(keep_alive)

    async def test_complete_without_keep_alive_is_reported_and_the_client_stopped(self):
        client = FakeProbeClient("Complete")
        result = await self.probe(client, False)
        self.assertEqual(result, {"status": "Complete", "session_info": None})
        self.assertEqual(client.stopped, 1)
        self.assertIsNone(self.sp.listener[0])

    async def test_complete_with_keep_alive_keeps_the_client_as_the_listener(self):
        client = FakeProbeClient("Complete")
        result = await self.probe(client, True)
        self.assertEqual(result["status"], "Complete")
        self.assertIs(self.sp.listener[0], client)
        self.assertEqual(client.stopped, 0)

    async def test_generating_with_session_info_is_reported_with_the_info(self):
        client = FakeProbeClient("Generating", dict(SESSION_INFO))
        result = await self.probe(client, False)
        self.assertEqual(result["status"], "Generating")
        self.assertEqual(result["session_info"]["Name"], SESSION_INFO["Name"])

    async def test_generating_without_session_info_is_still_generating(self):
        client = FakeProbeClient("Generating", None, alive=True)
        result = await self.probe(client, True)
        self.assertEqual(result, {"status": "Generating", "session_info": None})
        self.assertIs(self.sp.listener[0], client)

    async def test_a_client_that_died_without_an_answer_is_unknown_and_stopped(self):
        client = FakeProbeClient(None, alive=False)
        result = await self.probe(client, True)
        self.assertEqual(result, {"status": None, "session_info": None})
        self.assertIsNone(self.sp.listener[0])
        self.assertEqual(client.stopped, 1)

    async def test_no_answer_within_the_wait_is_unknown(self):
        client = FakeProbeClient(None, alive=True)
        with mock.patch.object(self.sp, "PROBE_WAIT_S", 0.3):
            result = await self.probe(client, False)
        self.assertEqual(result["status"], None)
        self.assertEqual(client.stopped, 1)

    async def test_the_probe_is_path_less_and_carries_the_keep_alive_flag(self):
        seen = {}

        def make(**kwargs):
            seen.update(kwargs)
            return FakeProbeClient("Complete")

        with mock.patch.object(self.sp, "F1SignalRClient", make):
            await self.sp.probe_archive(True)
        self.assertIsNone(seen["cache_path"])
        self.assertIs(seen["keep_alive"], True)

    async def test_the_previous_listener_is_stopped_before_a_new_probe(self):
        old = FakeProbeClient("Complete")
        self.sp.listener[0] = old
        await self.probe(FakeProbeClient("Complete"), False)
        self.assertEqual(old.stopped, 1)


class StateText(unittest.TestCase):
    def test_live_and_awaiting_texts(self):
        sp = load_fresh_poller()
        self.assertEqual(sp._state_text({"connected": True, "session_live": True}),
                         "connected, session is live")
        self.assertEqual(sp._state_text({"connected": True, "session_live": False}),
                         "connected, awaiting session start")
        self.assertTrue(sp._state_text({"connected": False, "session_live": False}).endswith(
            "not connected yet, retrying"))


class RunningCaptureTick(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sp = load_fresh_poller()
        lc = self.sp.live_capture
        for name, new in [
            ("get_status", mock.Mock(return_value={"status": "running"})),
            ("archive_complete", mock.Mock(return_value=False)),
            ("signalr_state", mock.Mock(return_value={"connected": True, "session_live": True})),
        ]:
            p = mock.patch.object(lc, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(self.sp, "_announce", mock.AsyncMock())
        p.start()
        self.addCleanup(p.stop)
        self.sp.active_capture.update({
            "session_id": "abc12345", "info": {"key": "k"}, "started_at": NOW - timedelta(minutes=10)})

    async def test_a_capture_healthy_for_a_minute_resets_the_failure_count(self):
        self.sp.failures[0] = 3
        wait = await self.sp.tick(NOW)
        self.assertEqual(wait, self.sp.CAPTURE_TICK_S)
        self.assertEqual(self.sp.failures[0], 0)

    async def test_a_young_capture_keeps_the_failure_count(self):
        self.sp.failures[0] = 3
        self.sp.active_capture["started_at"] = NOW - timedelta(seconds=5)
        await self.sp.tick(NOW)
        self.assertEqual(self.sp.failures[0], 3)

if __name__ == "__main__":
    unittest.main()
