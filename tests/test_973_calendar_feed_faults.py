"""973 calendar feed faults."""
import asyncio
import ipaddress
import json
import shutil
import socket
import subprocess
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import main
from app.services import calendar_service, document_service, event_key_service

YEAR = 2099
HTML_BODY = "<html><body>Not a calendar</body></html>"
JSON_BODY = '{"error": "not a calendar", "events": []}'
EMPTY_VCALENDAR = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//test//EN\nEND:VCALENDAR\n"
NON_F1_VCALENDAR = (
    "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//test//EN\nBEGIN:VEVENT\nUID:x@test\n"
    "DTSTAMP:20990101T000000Z\nDTSTART:20990306T113000Z\nSUMMARY:Dentist\nEND:VEVENT\n"
    "END:VCALENDAR\n")


def _vevent(session_type, event_name, start, end=None, location=None):
    lines = ["BEGIN:VEVENT", f"UID:{session_type}{event_name}{start}@test",
             "DTSTAMP:20990101T000000Z", f"DTSTART:{start}"]
    if end:
        lines.append(f"DTEND:{end}")
    lines.append(f"SUMMARY:F1: {session_type} ({event_name})")
    if location:
        lines.append(f"LOCATION:{location}")
    lines.append("END:VEVENT")
    return "\n".join(lines)


def _ics(events):
    body = "\n".join(_vevent(**e) for e in events)
    return "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//test//EN\n" + body + "\nEND:VCALENDAR\n"


BAHRAIN = [
    {"session_type": "Practice 1", "event_name": "Bahrain Grand Prix",
     "start": "20990306T113000Z", "end": "20990306T143000Z", "location": "Sakhir"},
    {"session_type": "Race", "event_name": "Bahrain Grand Prix",
     "start": "20990308T150000Z", "end": "20990308T170000Z", "location": "Sakhir"},
]


def _blocked_connect(real_connect):
    def connect(self, address):
        host = address[0] if isinstance(address, tuple) else address
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if not loopback:
            raise AssertionError(f"test attempted a non-loopback connection to {address!r}")
        return real_connect(self, address)
    return connect


class _FeedFaultBase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.cache_dir = Path(self._tmpdir.name)

        for target, attr in ((calendar_service, "CACHE_DIR"), (main, "CACHE_DIR"),
                             (document_service, "CACHE_DIR")):
            patcher = mock.patch.object(target, attr, self.cache_dir)
            patcher.start()
            self.addCleanup(patcher.stop)

        guard = mock.patch.object(
            socket.socket, "connect", _blocked_connect(socket.socket.connect))
        guard.start()
        self.addCleanup(guard.stop)

        listeners = list(calendar_service._change_listeners)
        self.addCleanup(lambda: calendar_service._change_listeners.__setitem__(
            slice(None), listeners))
        calendar_service._year_locks.clear()
        calendar_service._schedule_cache.clear()
        self.addCleanup(calendar_service._schedule_cache.clear)

        self.notified = []
        calendar_service.add_change_listener(self._on_changed)
        self.addCleanup(calendar_service.remove_change_listener, self._on_changed)

    def _on_changed(self):
        self.notified.append(1)

    def store_file(self):
        return calendar_service._store_path(YEAR)

    def seed_store(self):
        with mock.patch.object(calendar_service, "_fetch", return_value=_ics(BAHRAIN)):
            calendar_service.refresh_store(YEAR)
        self.notified.clear()
        return self.store_file().read_bytes()


class WrongFeedRefreshStore(_FeedFaultBase):

    def _assert_refresh_rejects(self, body):
        with mock.patch.object(calendar_service, "_fetch", return_value=body):
            with self.assertRaises(Exception) as ctx:
                calendar_service.refresh_store(YEAR)
        self.assertFalse(self.store_file().exists())
        self.assertEqual(self.notified, [])
        return ctx.exception

    def test_html_body_is_rejected_without_writing_store_or_notifying(self):
        self._assert_refresh_rejects(HTML_BODY)

    def test_json_body_is_rejected_without_writing_store_or_notifying(self):
        self._assert_refresh_rejects(JSON_BODY)

    def test_truncated_mid_vevent_body_is_rejected_without_writing_store(self):
        truncated = _ics(BAHRAIN)[:_ics(BAHRAIN).index("END:VEVENT")]
        self._assert_refresh_rejects(truncated)

    def test_http_error_page_body_with_exit_zero_is_rejected(self):
        self._assert_refresh_rejects("<html><h1>503 Service Unavailable</h1></html>")

    def test_valid_ics_with_utf8_bom_is_accepted(self):
        with mock.patch.object(calendar_service, "_fetch", return_value="﻿" + _ics(BAHRAIN)):
            store, changed = calendar_service.refresh_store(YEAR)
        self.assertEqual(changed, {"Bahrain Grand Prix"})
        self.assertTrue(self.store_file().exists())

    def test_fetch_decodes_a_bom_prefixed_body_without_the_bom(self):
        result = mock.Mock(returncode=0, stdout=b"\xef\xbb\xbf" + _ics(BAHRAIN).encode("utf-8"))
        with mock.patch.object(calendar_service.subprocess, "run", return_value=result):
            self.assertFalse(calendar_service._fetch("http://x").startswith("﻿"))

    def test_valid_ics_with_crlf_line_endings_is_accepted(self):
        body = _ics(BAHRAIN).replace("\n", "\r\n")
        with mock.patch.object(calendar_service, "_fetch", return_value=body):
            store, changed = calendar_service.refresh_store(YEAR)
        self.assertEqual(changed, {"Bahrain Grand Prix"})
        self.assertTrue(self.store_file().exists())


class WrongFeedRetryPath(_FeedFaultBase):

    def test_non_ics_body_on_every_attempt_retries_three_times_with_backoff_and_reraises(self):
        fetch = mock.Mock(return_value=HTML_BODY)
        with mock.patch.object(calendar_service, "_fetch", fetch), \
             mock.patch.object(calendar_service.time, "sleep") as sleep, \
             self.assertLogs(calendar_service.logger, "WARNING") as logs:
            with self.assertRaises(Exception):
                calendar_service.get_event_schedule(YEAR, force=True)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1.0, 2.0])
        warnings = [r.getMessage() for r in logs.records if r.levelname == "WARNING"]
        self.assertEqual(len(warnings), 3)
        for n, message in enumerate(warnings, start=1):
            self.assertIn(f"Calendar refresh for {YEAR} failed on attempt {n}/3", message)
        self.assertFalse(self.store_file().exists())

    def test_wrong_feed_does_not_destroy_good_data_on_disk(self):
        before = self.seed_store()
        with mock.patch.object(calendar_service, "_fetch", return_value=HTML_BODY), \
             mock.patch.object(calendar_service.time, "sleep"), \
             self.assertLogs(calendar_service.logger, "WARNING"):
            schedule = calendar_service.get_event_schedule(YEAR, force=True)
        self.assertEqual(set(schedule["EventName"]), {"Bahrain Grand Prix"})
        self.assertEqual(self.store_file().read_bytes(), before)
        self.assertEqual(self.notified, [])

    def test_timeout_expired_from_fetch_is_retried_like_any_other_failure(self):
        fetch = mock.Mock(side_effect=subprocess.TimeoutExpired(["curl"], 30))
        with mock.patch.object(calendar_service, "_fetch", fetch), \
             mock.patch.object(calendar_service.time, "sleep"), \
             self.assertLogs(calendar_service.logger, "WARNING"):
            with self.assertRaises(subprocess.TimeoutExpired):
                calendar_service.get_event_schedule(YEAR, force=True)
        self.assertEqual(fetch.call_count, 3)


class EmptyFeed(_FeedFaultBase):

    def test_valid_vcalendar_without_vevent_raises_no_sessions_and_creates_no_file(self):
        with mock.patch.object(calendar_service, "_fetch", return_value=EMPTY_VCALENDAR):
            with self.assertRaisesRegex(RuntimeError, "no sessions parsed"):
                calendar_service.refresh_store(YEAR)
        self.assertFalse(self.store_file().exists())
        self.assertEqual(self.notified, [])

    def test_vevents_that_are_not_f1_sessions_count_as_empty(self):
        with mock.patch.object(calendar_service, "_fetch", return_value=NON_F1_VCALENDAR):
            with self.assertRaisesRegex(RuntimeError, "no sessions parsed"):
                calendar_service.refresh_store(YEAR)
        self.assertFalse(self.store_file().exists())

    def test_empty_body_raises_and_creates_no_file(self):
        with mock.patch.object(calendar_service, "_fetch", return_value=""):
            with self.assertRaises(ValueError):
                calendar_service.refresh_store(YEAR)
        self.assertFalse(self.store_file().exists())

    def test_empty_feed_leaves_existing_active_events_active_and_file_untouched(self):
        for body in ("", EMPTY_VCALENDAR):
            with self.subTest(body=body[:20]):
                before = self.seed_store()
                with mock.patch.object(calendar_service, "_fetch", return_value=body):
                    with self.assertRaises(Exception):
                        calendar_service.refresh_store(YEAR)
                self.assertEqual(self.store_file().read_bytes(), before)
                events = json.loads(before)["events"]
                self.assertEqual({e["status"] for e in events}, {"active"})
                self.assertEqual(self.notified, [])


class UnreachableFeedAtStart(_FeedFaultBase):

    def test_patched_fetch_failing_every_attempt_raises_curl_failed_after_three_attempts(self):
        fetch = mock.Mock(side_effect=RuntimeError("curl failed (exit 7) fetching x: refused"))
        with mock.patch.object(calendar_service, "_fetch", fetch), \
             mock.patch.object(calendar_service.time, "sleep") as sleep, \
             self.assertLogs(calendar_service.logger, "WARNING"):
            with self.assertRaisesRegex(RuntimeError, "curl failed"):
                calendar_service.get_event_schedule(YEAR, force=True)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1.0, 2.0])
        self.assertFalse(self.store_file().exists())

    @unittest.skipUnless(shutil.which("curl"), "curl not installed")
    def test_real_curl_against_closed_loopback_port_raises_curl_failed_after_three_attempts(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        url = f"http://127.0.0.1:{port}/f1.ics"
        real_get = calendar_service.settings.get

        def fake_get(path, default=None):
            return url if path == "endpoints.f1CalendarIcsUrl" else real_get(path, default)

        sleep = mock.Mock()
        time_stub = types.SimpleNamespace(sleep=sleep, monotonic=time.monotonic)
        with mock.patch.object(calendar_service.settings, "get", side_effect=fake_get), \
             mock.patch.object(calendar_service, "time", time_stub), \
             self.assertLogs(calendar_service.logger, "WARNING") as logs:
            with self.assertRaisesRegex(RuntimeError, r"curl failed \(exit 7\)"):
                calendar_service.get_event_schedule(YEAR, force=True)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1.0, 2.0])
        self.assertEqual(len([r for r in logs.records if r.levelname == "WARNING"]), 3)
        self.assertFalse(self.store_file().exists())

    def test_two_failures_then_valid_feed_recovers_on_third_attempt(self):
        fetch = mock.Mock(side_effect=[
            RuntimeError("curl failed (exit 7)"), RuntimeError("curl failed (exit 7)"),
            _ics(BAHRAIN)])
        with mock.patch.object(calendar_service, "_fetch", fetch), \
             mock.patch.object(calendar_service.time, "sleep"), \
             self.assertLogs(calendar_service.logger, "WARNING") as logs:
            schedule = calendar_service.get_event_schedule(YEAR, force=True)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(len([r for r in logs.records if r.levelname == "WARNING"]), 2)
        self.assertEqual(set(schedule["EventName"]), {"Bahrain Grand Prix"})
        self.assertTrue(self.store_file().exists())


class _Runaway(BaseException):
    pass


class _RecordingNotice(main.TrackMapNoticeState):
    def __init__(self, on_wait=None):
        super().__init__()
        self.waits = []
        self._on_wait = on_wait

    async def wait_change(self, timeout=None):
        self.waits.append(timeout)
        if self._on_wait is not None:
            await self._on_wait()
        raise asyncio.CancelledError()


def _sched(**overrides):
    base = {"serverReadyGraceSeconds": 0, "trackMapDiscoveryDailyIntervalSeconds": 86400,
            "trackMapDiscoveryHourlyIntervalSeconds": 3600, "pollErrorRecoverySeconds": 47}
    base.update(overrides)
    return lambda key, default=None: base.get(key, default)


class _PollBase(_FeedFaultBase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        for name in ("_track_map_calendar_poll_failures", "_track_map_fia_poll_failures"):
            patcher = mock.patch.object(main, name, 0)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sleeps = []


class CalendarPollWithUnreachableFeed(_PollBase):

    async def _run_calendar_poll(self, loops, fetch):
        state = main.TrackMapNoticeState()
        sleeps = self.sleeps

        async def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) > loops + 1:
                raise _Runaway("calendar loop did not stop")
            if len(sleeps) > loops:
                raise asyncio.CancelledError()

        with mock.patch.object(main, "_sched_num", _sched()), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(calendar_service, "_fetch", fetch), \
             mock.patch.object(calendar_service.time, "sleep"), \
             mock.patch.object(main, "get_event_schedule",
                               wraps=calendar_service.get_event_schedule) as schedule, \
             mock.patch("asyncio.sleep", side_effect=fake_sleep), \
             self.assertLogs(main.logger, "ERROR") as logs:
            try:
                await main.track_map_calendar_poll_task()
            except asyncio.CancelledError:
                pass
        return state, schedule, logs

    async def test_unreachable_feed_logs_counted_errors_and_sleeps_recovery_interval(self):
        fetch = mock.Mock(side_effect=RuntimeError("curl failed (exit 7) fetching x"))
        state, schedule, logs = await self._run_calendar_poll(3, fetch)

        errors = [r.getMessage() for r in logs.records if r.levelname == "ERROR"]
        self.assertEqual(len(errors), 3)
        for n, message in enumerate(errors, start=1):
            self.assertIn("Error in track map calendar poll task", message)
            self.assertIn(f"({n} consecutive failure(s))", message)
            self.assertIn("curl failed", message)
        self.assertEqual(self.sleeps[0], 0)
        self.assertEqual(self.sleeps[1:4], [47, 47, 47])
        self.assertNotIn(86400, self.sleeps)
        self.assertEqual(schedule.call_count, 3)
        for call in schedule.call_args_list:
            self.assertEqual(call.kwargs.get("force"), True)
        self.assertEqual(fetch.call_count, 9)
        self.assertIsNone(state.snapshot())

    async def test_wrong_non_ics_feed_is_handled_like_an_unreachable_one(self):
        fetch = mock.Mock(return_value=HTML_BODY)
        state, _, logs = await self._run_calendar_poll(1, fetch)
        errors = [r.getMessage() for r in logs.records if r.levelname == "ERROR"]
        self.assertEqual(len(errors), 1)
        self.assertIn("Error in track map calendar poll task (1 consecutive failure(s))", errors[0])
        self.assertEqual(self.sleeps[1], 47)
        self.assertIsNone(state.snapshot())
        self.assertFalse(self.store_file().exists())


class EmptyScheduleAndRefusedFia(_PollBase):

    @staticmethod
    def _refused(*args, **kwargs):
        return subprocess.CompletedProcess(
            args[0], 22, b"", b"curl: (22) The requested URL returned error: 503")

    async def test_empty_store_with_refused_fia_never_contacts_fia_and_fia_poll_idles(self):
        state = _RecordingNotice()
        real_sleep = asyncio.sleep

        async def fake_sleep(seconds):
            self.sleeps.append(seconds)
            if len(self.sleeps) > 2:
                raise asyncio.CancelledError()
            await real_sleep(0)

        with mock.patch.object(main, "_sched_num", _sched()), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(calendar_service, "_fetch",
                               side_effect=RuntimeError("curl failed (exit 7)")), \
             mock.patch.object(calendar_service.time, "sleep"), \
             mock.patch.object(document_service.subprocess, "run",
                               side_effect=self._refused) as fia_run, \
             mock.patch("asyncio.sleep", side_effect=fake_sleep), \
             self.assertLogs(main.logger, "ERROR") as logs:
            await asyncio.gather(main.track_map_calendar_poll_task(),
                                 main.track_map_fia_poll_task(),
                                 return_exceptions=True)

        errors = [r.getMessage() for r in logs.records if r.levelname == "ERROR"]
        self.assertGreaterEqual(len(errors), 1)
        self.assertTrue(all("Error in track map calendar poll task" in e for e in errors))
        self.assertEqual(fia_run.call_count, 0)
        self.assertEqual(state.waits, [None])
        self.assertIsNone(state.current)
        self.assertIn(47, self.sleeps)
        self.assertNotIn(86400, self.sleeps)

    async def test_session_within_24h_with_refused_fia_logs_build_failed_error_and_waits_hourly(self):
        start = datetime.now(timezone.utc) + timedelta(hours=5)
        notice = main.TrackMapNotice(YEAR, "Bahrain Grand Prix", "bahrain-gp", start)
        fia_calls = []

        def refused(*args, **kwargs):
            fia_calls.append(args[0])
            return self._refused(*args, **kwargs)

        builds = []

        async def settle_builds():
            builds.extend(main._track_map_builds.values())
            await asyncio.gather(*builds, return_exceptions=True)

        state = _RecordingNotice(on_wait=settle_builds)
        state.current = notice

        async def fake_sleep(seconds):
            self.sleeps.append(seconds)

        with mock.patch.object(main, "_sched_num", _sched()), \
             mock.patch.object(main, "_track_map_notice", state), \
             mock.patch.object(document_service.subprocess, "run", side_effect=refused), \
             mock.patch.object(main.session_manager, "broadcast_for_event",
                               new=mock.AsyncMock()), \
             mock.patch.object(main, "_track_map_builds", {}), \
             mock.patch.object(main, "_track_map_build_errors", {}), \
             mock.patch.object(main, "_track_map_build_failed_at", {}), \
             mock.patch("asyncio.sleep", side_effect=fake_sleep), \
             self.assertLogs(main.logger, "ERROR") as logs:
            await main.track_map_fia_poll_task()

        errors = [r.getMessage() for r in logs.records if r.levelname == "ERROR"]
        self.assertTrue(any("Track map build failed for" in e and "curl failed (exit 22)" in e
                            for e in errors), errors)
        self.assertEqual(len(fia_calls), 1)
        self.assertIn("curl", fia_calls[0][0])
        self.assertEqual(state.waits, [3600])
        self.assertEqual(len(builds), 1)
        self.assertIs(state.current, notice)
        self.assertEqual(main._track_map_fia_poll_failures, 0)


if __name__ == "__main__":
    unittest.main()
