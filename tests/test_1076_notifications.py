import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from app import main
from app.services import session_poller as sp
from app.services.live_capture import live_capture


class Collector:
    def __init__(self):
        self.sent = []

    def __call__(self, title, message, priority="default", tags="formula1"):
        self.sent.append((title, message, priority, tags))
        return True


class NotifyBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.out = Collector()
        for p in (mock.patch.object(main, "send_notification", self.out),
                  mock.patch.object(main.settings, "get", side_effect=lambda k, d=None: True if k == "ntfy.sessionLive" else d)):
            p.start()
            self.addCleanup(p.stop)


class ConnectionAndSessionInfo(NotifyBase):
    async def test_connected_notification(self):
        await main._on_connected({"event_name": "Brazilian Grand Prix", "session_name": "Practice1"})
        self.assertEqual(self.out.sent, [(
            "F1 Live: connected",
            "Connected to F1 live timing for Brazilian Grand Prix - Practice1. Waiting for the session to start.",
            "default", "satellite,formula1")])

    async def test_first_session_info_is_the_detection_notification(self):
        sp.active_capture["info"] = {"event_name": "Brazilian Grand Prix"}
        self.addCleanup(sp.clear_active)
        await main._on_session_info({"Key": 11500, "Type": "Practice", "Name": "Practice 1"}, True)
        title, message, priority, _ = self.out.sent[0]
        self.assertEqual((title, priority), ("F1 Live: session detected", "urgent"))
        self.assertIn("Key=11500, Type=Practice, Name=Practice 1", message)

    async def test_later_session_info_updates_notify_too(self):
        sp.active_capture["info"] = {"event_name": "Brazilian Grand Prix"}
        self.addCleanup(sp.clear_active)
        await main._on_session_info({"ArchiveStatus": {"Status": "Generating"}}, False)
        self.assertEqual(self.out.sent[0][0], "F1 Live: session info updated")
        self.assertIn("ArchiveStatus", self.out.sent[0][1])

    async def test_notifications_respect_the_session_live_setting(self):
        with mock.patch.object(main.settings, "get", side_effect=lambda k, d=None: False if k == "ntfy.sessionLive" else d):
            await main._on_connected({"event_name": "E", "session_name": "S"})
        self.assertEqual(self.out.sent, [])

    def test_hooks_are_registered(self):
        self.assertIn(main._on_connected, sp.connect_hooks)
        self.assertIn(main._on_capture_started, sp.start_hooks)
        self.assertIn(main._on_session_info, live_capture.session_info_listeners)

    async def test_detection_hook_no_longer_sends_a_live_notification(self):
        with mock.patch.object(main, "_ensure_track_map_on_demand", new=mock.AsyncMock()):
            await main._on_capture_started({"event_name": "E", "cache_key": "c"})
            await asyncio.sleep(0)
        self.assertEqual(self.out.sent, [])

    async def test_capture_loop_calls_the_listener_with_first_flag(self):
        seen = []

        async def listener(data, first):
            seen.append((data.get("Key"), first))

        svc = type(live_capture)()
        svc.session_info_listeners.append(listener)
        for first_expected, data in ((True, {"Key": 1}), (False, {"Key": 2})):
            first = not svc._info_seen
            svc._info_seen = True
            for cb in svc.session_info_listeners:
                await cb(data, first)
            self.assertEqual(seen[-1][1], first_expected)


class TrackMapNotifications(NotifyBase):
    def setUp(self):
        super().setUp()
        self.record = {"local_path": "/tmp/x.pdf", "track_map_page": 1}

    def patches(self, record, build_side_effect=None, exists=True):
        return [
            mock.patch.object(main.document_service, "fetch_event_document", return_value=record),
            mock.patch.object(main.event_key_service, "resolve_event", return_value={"cache_key": "k"}),
            mock.patch.object(main, "_build_track_map_for_event", new=mock.AsyncMock(side_effect=build_side_effect)),
            mock.patch.object(main, "_track_map_exists", return_value=exists),
            mock.patch.object(main.document_service, "record_document"),
        ]

    async def run_build(self, *ps):
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        return await main._run_track_map_build(2026, "Brazilian Grand Prix")

    async def test_nothing_is_sent_when_no_document_is_available(self):
        out = await self.run_build(*self.patches(None))
        self.assertEqual((out, self.out.sent), ("no_document", []))

    async def test_found_then_generated_notifications(self):
        out = await self.run_build(*self.patches(self.record))
        self.assertEqual(out, "built")
        self.assertEqual([t for t, *_ in self.out.sent], ["F1 Live: circuit map found", "F1 Live: track map ready"])
        self.assertEqual(self.out.sent[0][1], "Circuit map document for Brazilian Grand Prix found on FIA.com.")
        self.assertEqual(self.out.sent[1][1], "Track map and metadata generated for Brazilian Grand Prix.")

    async def test_files_not_written_notifies_error(self):
        await self.run_build(*self.patches(self.record, exists=False))
        self.assertEqual(self.out.sent[-1][0], "F1 Live: track map error")
        self.assertEqual(self.out.sent[-1][2], "high")

    async def test_exception_notifies_error_and_reraises(self):
        for p in self.patches(self.record, build_side_effect=RuntimeError("bad pdf")):
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(RuntimeError):
            await main._run_track_map_build(2026, "Brazilian Grand Prix")
        self.assertEqual(self.out.sent[-1][0], "F1 Live: track map error")
        self.assertIn("bad pdf", self.out.sent[-1][1])


class CalendarRefreshCadence(unittest.TestCase):
    NOW = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)

    def test_hourly_when_the_next_event_is_within_24_hours(self):
        self.assertEqual(main._self_heal_interval(self.NOW, self.NOW + timedelta(hours=23), 3600), 3600)
        self.assertEqual(main._self_heal_interval(self.NOW, self.NOW + timedelta(hours=24), 3600), 3600)

    def test_daily_cap_when_far_away_and_wakes_when_entering_the_24h_zone(self):
        self.assertEqual(main._self_heal_interval(self.NOW, self.NOW + timedelta(days=10), 3600), 24 * 3600)
        self.assertEqual(main._self_heal_interval(self.NOW, self.NOW + timedelta(hours=24, minutes=30), 3600), 3600)
        self.assertEqual(main._self_heal_interval(self.NOW, self.NOW + timedelta(hours=30), 3600), 6 * 3600)

    def test_hourly_when_no_next_event_is_known(self):
        self.assertEqual(main._self_heal_interval(self.NOW, None, 3600), 3600)


if __name__ == "__main__":
    unittest.main()
