import asyncio
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from app import settings as settings_store
from app.services import live_capture
from app.services.live_capture import LiveCaptureService

URL = "https://rdio.formula1.com/rdio-prod/livetimingts/hls.m3u8"
NOW = datetime(2026, 10, 6, 12, 0, 0, tzinfo=timezone.utc)


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW if tz is not None else NOW.replace(tzinfo=None)


def info(start_local, offset="00:00:00"):
    return {"StartDate": start_local, "GmtOffset": offset}


def settings_with(flags):
    def get(path, default=None):
        return flags.get(path, default)
    return get


class DecisionBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = Path(self._tmp.name)
        self.svc = LiveCaptureService(cache_dir=self._tmp.name)
        self.svc._audio_scheduled = False
        self.svc._capture_session_type = "race"
        self.svc._finalised_seen = False
        self.svc._audio_stream_url = URL
        self.started = []
        for p in (
            mock.patch.object(self.svc, "_start_audio",
                              lambda *a, **k: self.started.append((a, k))),
            mock.patch.object(live_capture, "datetime", FixedDatetime),
            mock.patch.object(settings_store, "get", settings_with({})),
        ):
            p.start()
            self.addCleanup(p.stop)


class AudioDisabledForSessionType(DecisionBase):
    async def _run(self, stype, flags):
        self.svc._capture_session_type = stype
        with mock.patch.object(settings_store, "get", settings_with(flags)):
            self.svc._schedule_audio_start({}, self.cache)

    async def test_race_off_never_starts_and_marks_scheduled(self):
        await self._run("race", {"audio.race": False})
        self.assertEqual(self.started, [])
        self.assertTrue(self.svc._audio_scheduled)

    async def test_practice_off_never_starts(self):
        await self._run("practice", {"audio.practice": False})
        self.assertEqual(self.started, [])
        self.assertTrue(self.svc._audio_scheduled)

    async def test_qualifying_off_never_starts(self):
        await self._run("qualifying", {"audio.qualifying": False})
        self.assertEqual(self.started, [])
        self.assertTrue(self.svc._audio_scheduled)

    async def test_flag_is_looked_up_per_session_type(self):
        await self._run("race", {"audio.practice": False, "audio.qualifying": False})
        self.assertEqual(len(self.started), 1)

    async def test_other_type_off_does_not_block_this_type(self):
        await self._run("practice", {"audio.race": False, "audio.qualifying": False})
        self.assertEqual(len(self.started), 1)

    async def test_flag_missing_defaults_to_enabled(self):
        await self._run("qualifying", {})
        self.assertEqual(len(self.started), 1)

    async def test_flag_true_starts(self):
        await self._run("race", {"audio.race": True})
        self.assertEqual(len(self.started), 1)

    async def test_no_session_type_skips_the_flag_lookup(self):
        for stype in (None, ""):
            self.svc._audio_scheduled = False
            self.started.clear()
            await self._run(stype, {"audio.race": False, "audio.practice": False,
                                    "audio.qualifying": False, "audio.None": False,
                                    "audio.": False})
            self.assertEqual(len(self.started), 1)

    async def test_flag_lookup_key_is_audio_dot_type(self):
        seen = []

        def get(path, default=None):
            seen.append((path, default))
            return default

        self.svc._capture_session_type = "qualifying"
        with mock.patch.object(settings_store, "get", get):
            self.svc._schedule_audio_start({}, self.cache)
        self.assertEqual([x for x in seen if x[0].startswith("audio")], [("audio.qualifying", True)])


class GuardClauses(DecisionBase):
    async def test_non_dict_data_is_ignored_and_does_not_consume_the_once(self):
        for bad in (None, "x", [], 5):
            self.svc._schedule_audio_start(bad, self.cache)
            self.assertFalse(self.svc._audio_scheduled)
        self.assertEqual(self.started, [])

    async def test_already_scheduled_is_a_noop(self):
        self.svc._audio_scheduled = True
        self.svc._schedule_audio_start({}, self.cache)
        self.assertEqual(self.started, [])

    async def test_once_only_second_session_info_does_nothing(self):
        self.svc._schedule_audio_start({}, self.cache)
        self.svc._schedule_audio_start({}, self.cache)
        self.svc._schedule_audio_start(info("2999-01-01T10:00:00"), self.cache)
        self.assertEqual(len(self.started), 1)


class StartNowCallSites(DecisionBase):
    def assertStartedNow(self):
        self.assertEqual(self.started, [((URL, self.cache), {})])
        self.assertTrue(self.svc._audio_scheduled)

    async def test_missing_both_fields_starts_now(self):
        self.svc._schedule_audio_start({}, self.cache)
        self.assertStartedNow()

    async def test_missing_start_date_starts_now(self):
        self.svc._schedule_audio_start({"GmtOffset": "01:00:00"}, self.cache)
        self.assertStartedNow()

    async def test_missing_gmt_offset_starts_now(self):
        self.svc._schedule_audio_start({"StartDate": "2999-01-01T10:00:00"}, self.cache)
        self.assertStartedNow()

    async def test_unparseable_start_date_starts_now(self):
        self.svc._schedule_audio_start(info("not-a-date"), self.cache)
        self.assertStartedNow()

    async def test_lead_time_in_the_past_starts_now(self):
        self.svc._schedule_audio_start(info("2026-10-06T11:00:00"), self.cache)
        self.assertStartedNow()

    async def test_future_session_start_starts_now(self):
        self.svc._schedule_audio_start(info("2999-01-01T10:00:00"), self.cache)
        self.assertStartedNow()

    async def test_session_start_already_passed_starts_now(self):
        self.svc._schedule_audio_start(info("2026-10-06T09:00:00"), self.cache)
        self.assertStartedNow()

    async def test_lead_exactly_now_starts_now(self):
        self.svc._schedule_audio_start(info("2026-10-06T12:10:00"), self.cache)
        self.assertStartedNow()

    async def test_lead_one_second_ago_starts_now(self):
        self.svc._schedule_audio_start(info("2026-10-06T12:09:59"), self.cache)
        self.assertStartedNow()

    async def test_session_start_inside_the_ten_minute_window_starts_now(self):
        self.svc._schedule_audio_start(info("2026-10-06T12:05:00"), self.cache)
        self.assertStartedNow()

    async def test_gmt_offset_is_applied_to_the_start(self):
        self.svc._schedule_audio_start(info("2026-10-06T14:09:00", "02:00:00"), self.cache)
        self.assertStartedNow()


class StartAudioFinalisedGuard(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = Path(self._tmp.name)
        self.svc = LiveCaptureService(cache_dir=self._tmp.name)

    def test_finalised_blocks_start_and_restart_without_touching_ffmpeg(self):
        self.svc._finalised_seen = True
        with mock.patch.object(live_capture.subprocess, "Popen") as popen, \
                mock.patch.object(self.svc, "_stop_audio") as stop:
            self.svc._start_audio(URL, self.cache)
        popen.assert_not_called()
        stop.assert_not_called()
        self.assertIsNone(self.svc._audio_process)

    def test_not_finalised_stops_the_old_process_then_starts_a_new_one(self):
        self.svc._finalised_seen = False
        order = []
        with mock.patch.object(live_capture.subprocess, "Popen",
                               lambda cmd, **kw: order.append("popen") or mock.Mock()), \
                mock.patch("app.services.audio_pdt_tracker.PdtTracker"), \
                mock.patch.object(self.svc, "_stop_audio",
                                  lambda cp: order.append("stop")):
            self.svc._start_audio(URL, self.cache)
        self.assertEqual(order, ["stop", "popen"])
        self.assertEqual(self.svc._audio_url, URL)


class FakeSignalR:
    def __init__(self, messages):
        self._messages = messages
        self.message_count = 0
        self.is_alive = True
        self.is_connected = True
        self.last_message_age = 0.0

    def start(self, loop):
        q = asyncio.Queue()
        for m in self._messages:
            q.put_nowait(m)
        return q

    def stop(self):
        return None

    def force_reconnect(self):
        return None


def timing(topic, data):
    return {"type": "timing", "topic": topic, "data": data}


AUDIO_STREAMS = timing("AudioStreams", {"Streams": [{"Language": "en", "Uri": URL}]})


DISCONNECT = {"type": "status", "status": "disconnected"}


class CaptureLoop(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = Path(self._tmp.name)
        self.svc = LiveCaptureService(cache_dir=self._tmp.name)
        self.starts = []
        self.stops = []
        self.analysis = []

    async def run_capture(self, messages, session_type="Race", prime=None):
        sid = "sid1"
        self.svc._captures[sid] = {
            "status": live_capture.CaptureStatus.CONNECTING, "cache_path": self.cache,
            "message_count": 0, "error": None, "session_type": session_type,
        }
        if prime:
            prime()

        async def fake_analysis(cp):
            self.analysis.append(cp)

        with mock.patch.object(live_capture, "F1SignalRClient",
                               lambda **kw: FakeSignalR(messages)), \
                mock.patch.object(live_capture, "datetime", FixedDatetime), \
                mock.patch.object(live_capture, "run_end_of_session_analysis", fake_analysis), \
                mock.patch.object(settings_store, "get", settings_with({})), \
                mock.patch.object(self.svc, "_start_audio",
                                  lambda *a, **k: self.starts.append(a)), \
                mock.patch.object(self.svc, "_stop_audio",
                                  lambda cp: self.stops.append(cp)):
            await self.svc._capture_loop(sid, self.cache)
            await asyncio.gather(*list(self.svc._analysis_tasks))
        return self.svc._captures[sid]

    async def test_session_info_starts_audio_once_per_capture(self):
        cap = await self.run_capture([
            AUDIO_STREAMS, timing("SessionInfo", {}), timing("SessionInfo", {}), DISCONNECT])
        self.assertEqual(cap["status"], live_capture.CaptureStatus.COMPLETED)
        self.assertEqual(self.starts, [(URL, self.cache)])

    async def test_state_is_reset_at_the_start_of_each_capture(self):
        def prime():
            self.svc._audio_scheduled = True
            self.svc._finalised_seen = True
            self.svc._ends_seen = True

        await self.run_capture([AUDIO_STREAMS, timing("SessionInfo", {}), DISCONNECT], prime=prime)
        self.assertEqual(self.starts, [(URL, self.cache)])
        self.assertFalse(self.svc._finalised_seen)
        self.assertFalse(self.svc._ends_seen)
        self.starts.clear()
        await self.run_capture([AUDIO_STREAMS, timing("SessionInfo", {}), DISCONNECT])
        self.assertEqual(self.starts, [(URL, self.cache)])

    async def test_session_type_comes_from_the_capture_and_selects_the_flag(self):
        flags = {"audio.practice": False}
        sid = "sid1"
        self.svc._captures[sid] = {
            "status": live_capture.CaptureStatus.CONNECTING, "cache_path": self.cache,
            "message_count": 0, "error": None, "session_type": "Practice 2",
        }
        with mock.patch.object(live_capture, "F1SignalRClient",
                               lambda **kw: FakeSignalR([timing("SessionInfo", {}), DISCONNECT])), \
                mock.patch.object(settings_store, "get", settings_with(flags)), \
                mock.patch.object(self.svc, "_start_audio",
                                  lambda *a, **k: self.starts.append(a)), \
                mock.patch.object(self.svc, "_stop_audio", lambda cp: None):
            await self.svc._capture_loop(sid, self.cache)
        self.assertEqual(self.starts, [])
        self.assertEqual(self.svc._capture_session_type, "practice")

    async def test_shootout_and_sprint_qualifying_names_map_to_the_qualifying_flag(self):
        for name in ("Sprint Shootout", "Sprint Qualifying", "Qualifying"):
            self.svc._audio_scheduled = False
            self.starts.clear()
            sid = "sid-" + name
            self.svc._captures[sid] = {
                "status": live_capture.CaptureStatus.CONNECTING, "cache_path": self.cache,
                "message_count": 0, "error": None, "session_type": name,
            }
            with mock.patch.object(live_capture, "F1SignalRClient",
                                   lambda **kw: FakeSignalR([timing("SessionInfo", {}), DISCONNECT])), \
                    mock.patch.object(settings_store, "get",
                                      settings_with({"audio.qualifying": False})), \
                    mock.patch.object(self.svc, "_start_audio",
                                      lambda *a, **k: self.starts.append(a)), \
                    mock.patch.object(self.svc, "_stop_audio", lambda cp: None):
                await self.svc._capture_loop(sid, self.cache)
            self.assertEqual(self.starts, [], name)
            self.assertEqual(self.svc._capture_session_type, "qualifying")

    async def test_finalised_sets_the_flag_and_does_not_stop_audio(self):
        await self.run_capture([timing("SessionStatus", {"Status": "Finalised"}), DISCONNECT])
        self.assertTrue(self.svc._finalised_seen)
        self.assertEqual(self.stops, [self.cache])
        self.assertEqual(self.analysis, [])

    async def test_ends_leaves_audio_running_and_starts_analysis(self):
        await self.run_capture([timing("SessionStatus", {"Status": "Ends"}), DISCONNECT])
        self.assertTrue(self.svc._ends_seen)
        self.assertEqual(self.stops, [self.cache])
        self.assertEqual(self.analysis, [self.cache])

    async def test_ends_is_handled_once(self):
        await self.run_capture([
            timing("SessionStatus", {"Status": "Ends"}),
            timing("SessionStatus", {"Status": "Ends"}), DISCONNECT])
        self.assertEqual(self.stops, [self.cache])
        self.assertEqual(self.analysis, [self.cache])

    async def test_other_statuses_do_not_stop_audio(self):
        await self.run_capture([
            timing("SessionStatus", {"Status": "Started"}),
            timing("SessionStatus", "Ends"),
            timing("Heartbeat", {"Status": "Ends"}), DISCONNECT])
        self.assertFalse(self.svc._ends_seen)
        self.assertFalse(self.svc._finalised_seen)
        self.assertEqual(self.stops, [self.cache])
        self.assertEqual(self.analysis, [])


if __name__ == "__main__":
    unittest.main()
