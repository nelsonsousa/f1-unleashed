import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import main
from app.services import calendar_service, event_key_service


class CalendarChangeSignalIsSafeWhenNobodyListens(unittest.IsolatedAsyncioTestCase):
    def test_ac5_notify_before_bind_is_a_noop(self):
        signal = main.CalendarChangeSignal()
        signal.notify()
        signal.clear()

    async def test_ac5_notify_after_unbind_does_not_wake_or_raise(self):
        signal = main.CalendarChangeSignal()
        signal.bind()
        signal.unbind()
        signal.notify()
        signal.clear()

    async def test_ac5_notify_after_loop_closed_is_swallowed(self):
        signal = main.CalendarChangeSignal()
        signal.bind()
        with mock.patch.object(signal._loop, "call_soon_threadsafe",
                               side_effect=RuntimeError("Event loop is closed")):
            signal.notify()

    async def test_ac3_notify_while_bound_sets_the_event(self):
        signal = main.CalendarChangeSignal()
        signal.bind()
        signal.notify()
        await asyncio.wait_for(signal._event.wait(), timeout=2.0)
        signal.clear()
        self.assertFalse(signal._event.is_set())

    async def test_ac4_sleep_returns_after_timeout_when_not_notified(self):
        signal = main.CalendarChangeSignal()
        signal.bind()
        await asyncio.wait_for(signal.sleep(0.01), timeout=2.0)

    async def test_ac3_sleep_returns_early_when_notified(self):
        signal = main.CalendarChangeSignal()
        signal.bind()
        signal.notify()
        await asyncio.wait_for(signal.sleep(3600), timeout=2.0)


class StoreHasEvents(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        p = mock.patch.object(calendar_service, "CACHE_DIR", self.root)
        p.start()
        self.addCleanup(p.stop)

    def _write(self, events, year=2026):
        path = event_key_service.season_path(self.root, year)
        path.mkdir(parents=True, exist_ok=True)
        (path / "schedule.json").write_text(
            json.dumps({"events": events, "last_updated_utc": None}))

    def test_ac1_missing_store_has_no_events(self):
        self.assertFalse(calendar_service.store_has_events(2026))

    def test_ac1_empty_store_has_no_events(self):
        self._write([])
        self.assertFalse(calendar_service.store_has_events(2026))

    def test_ac1_store_with_an_event_has_events(self):
        self._write([{"year": 2026, "event_name": "Test Grand Prix",
                      "status": "active", "sessions": []}])
        self.assertTrue(calendar_service.store_has_events(2026))

    def test_ac1_other_year_store_does_not_count(self):
        self._write([{"year": 2026, "event_name": "Test Grand Prix",
                      "status": "active", "sessions": []}])
        self.assertFalse(calendar_service.store_has_events(2027))


class ChangeListenerRegistry(unittest.TestCase):
    def test_ac3_registering_the_same_listener_twice_notifies_it_once(self):
        calls = []
        cb = lambda: calls.append(1)
        calendar_service.add_change_listener(cb)
        calendar_service.add_change_listener(cb)
        self.addCleanup(calendar_service.remove_change_listener, cb)
        calendar_service._notify_changed()
        self.assertEqual(calls, [1])

    def test_ac3_removed_listener_is_not_notified(self):
        calls = []
        cb = lambda: calls.append(1)
        calendar_service.add_change_listener(cb)
        calendar_service.remove_change_listener(cb)
        calendar_service._notify_changed()
        self.assertEqual(calls, [])

    def test_ac3_removing_an_unregistered_listener_is_harmless(self):
        calendar_service.remove_change_listener(lambda: None)
