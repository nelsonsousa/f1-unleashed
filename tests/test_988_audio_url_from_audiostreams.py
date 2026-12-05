import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import settings as settings_store
from app.services import live_capture
from app.services.live_capture import LiveCaptureService

SIM = "http://sim.local:9099/hls.m3u8"
SIM2 = "https://sim2.local/other/hls.m3u8"
REAL = "https://rdio.formula1.com/rdio-prod/livetimingts/hls.m3u8"
CRED = "user" + ":" + "HUNTER2"
DISCONNECT = {"type": "status", "status": "disconnected"}


def timing(topic, data):
    return {"type": "timing", "topic": topic, "data": data}


def stream(language, uri, name="s"):
    return {"Name": name, "Language": language, "Uri": uri,
            "Path": "p/stream.m3u8", "Utc": "2026-10-10T13:16:51.746Z"}


def audio_streams(*streams):
    return timing("AudioStreams", {"Streams": list(streams), "_kf": True})


def session_info(data=None):
    return timing("SessionInfo", {} if data is None else data)


def status(name):
    return timing("SessionStatus", {"Status": name})


class FakeSignalR:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.message_count = 0
        self.is_alive = True
        self.is_connected = True
        self.last_message_age = 0.0

    def start(self, loop):
        return self.queue

    def stop(self):
        return None

    def force_reconnect(self):
        return None


class Base(unittest.IsolatedAsyncioTestCase):
    session_type = "Race"

    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.cache = self.root / "capture"
        self.cache.mkdir()
        self.svc = LiveCaptureService(cache_dir=str(self.root))
        self.svc._SIGNALR_CHECK_S = 600
        self.flags = {}
        self.popen_cmds = []
        self.tracker_urls = []
        self.signalr = None
        self.tasks = []
        self.analysis = []
        outer = self

        def fake_popen(cmd, **kw):
            outer.popen_cmds.append(cmd)
            return mock.Mock(poll=lambda: None)

        class FakeTracker:
            def __init__(self, url, cache_path, stream_lag_fn=None, gate=None):
                outer.tracker_urls.append(url)

            def start(self):
                return None

            def stop(self):
                return None

            def join(self, timeout=None):
                return None

        async def fake_analysis(cp):
            outer.analysis.append(cp)

        def get(path, default=None):
            return self.flags.get(path, default)

        for p in (
            mock.patch.object(live_capture, "F1SignalRClient", self._make_signalr),
            mock.patch.object(live_capture.subprocess, "Popen", fake_popen),
            mock.patch("app.services.audio_pdt_tracker.PdtTracker", FakeTracker),
            mock.patch.object(live_capture, "run_end_of_session_analysis", fake_analysis),
            mock.patch.object(settings_store, "get", get),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self._cancel_all)

    def _make_signalr(self, **kw):
        self.signalr = FakeSignalR()
        return self.signalr

    def _cancel_all(self):
        for t in self.tasks:
            if not t.done():
                t.cancel()

    async def settle(self, seconds=0.05):
        await asyncio.sleep(seconds)

    async def begin(self, sid="sid1", cache=None):
        cache = cache or self.cache
        self.svc._captures[sid] = {
            "status": live_capture.CaptureStatus.CONNECTING, "cache_path": cache,
            "message_count": 0, "error": None, "session_type": self.session_type,
        }
        task = asyncio.create_task(self.svc._capture_loop(sid, cache))
        self.tasks.append(task)
        await self.settle()
        return task

    async def send(self, *messages):
        for m in messages:
            self.signalr.queue.put_nowait(m)
        await self.settle()

    async def end(self, task):
        await self.send(DISCONNECT)
        await asyncio.wait_for(task, timeout=10)

    def ffmpeg_inputs(self):
        return [c[c.index("-i") + 1] for c in self.popen_cmds]

    async def wait_for(self, predicate, timeout=5.0):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not predicate() and loop.time() < deadline:
            await asyncio.sleep(0.02)


class UrlSelection(Base):
    async def test_uses_the_uri_from_audiostreams_not_the_real_one(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        self.assertEqual(self.tracker_urls, [SIM])
        await self.end(task)

    async def test_english_stream_preferred_over_another_language(self):
        task = await self.begin()
        await self.send(audio_streams(stream("fr", SIM2), stream("en", SIM)), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)

    async def test_first_usable_uri_when_there_is_no_english_stream(self):
        task = await self.begin()
        await self.send(audio_streams(
            stream("de", ""), stream("fr", None), stream("it", 5),
            stream("es", SIM), stream("pt", SIM2)), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)

    async def test_real_shaped_message_yields_the_formula1_url(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", REAL, "Live coverage (EN)")), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [REAL])
        await self.end(task)

    async def test_malformed_payloads_are_ignored_and_keep_the_learned_url(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)))
        for bad in (None, "x", [], 5, {}, {"Streams": None}, {"Streams": {}},
                    {"Streams": "x"}, {"Streams": []}, {"Streams": [None, 3, "x", []]},
                    {"Streams": [stream("en", ""), stream("fr", None), stream("de", 7)]}):
            await self.send(timing("AudioStreams", bad))
        await self.send(session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)

    async def test_malformed_payload_alone_leaves_audio_deferred(self):
        task = await self.begin()
        await self.send(timing("AudioStreams", {"Streams": []}), session_info())
        self.assertEqual(self.popen_cmds, [])
        await self.end(task)

    async def test_later_valid_message_replaces_the_learned_url(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)), audio_streams(stream("en", SIM2)),
                        session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM2])
        await self.end(task)


class SchemeRestriction(Base):
    BAD = ("file:///etc/passwd", "rtmp://host/live", "ftp://host/x.m3u8",
           "concat:a|b", "//host/x.m3u8", "sim.local/hls.m3u8", "http:///nohost", "http://[::1/x.m3u8", " ")

    async def test_non_http_schemes_are_rejected_and_audio_does_not_start(self):
        task = await self.begin()
        for bad in self.BAD:
            await self.send(audio_streams(stream("en", bad)))
        await self.send(session_info())
        self.assertEqual(self.popen_cmds, [])
        await self.end(task)

    async def test_rejected_url_does_not_replace_a_learned_one(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)),
                        audio_streams(stream("en", "file:///etc/passwd")), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)

    async def test_https_is_accepted(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM2)), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM2])
        await self.end(task)

    async def test_rejection_warns_without_credentials_or_query(self):
        task = await self.begin()
        with self.assertLogs(live_capture.logger, level="WARNING") as cm:
            await self.send(audio_streams(
                stream("en", "ftp://" + CRED + "@host/x.m3u8?token=SECRETQ")))
        text = "\n".join(cm.output)
        self.assertNotIn("HUNTER2", text)
        self.assertNotIn("SECRETQ", text)
        self.assertNotIn("user", text)
        await self.end(task)

    async def test_accepted_url_logging_by_the_handler_hides_credentials_and_query(self):
        task = await self.begin()
        with self.assertLogs(live_capture.logger, level="INFO") as cm:
            await self.send(audio_streams(
                stream("en", "https://" + CRED + "@host.example/x.m3u8?token=SECRETQ")))
        text = "\n".join(r for r in cm.output if "Started audio recording" not in r)
        self.assertNotIn("HUNTER2", text)
        self.assertNotIn("SECRETQ", text)
        await self.end(task)


class Deferral(Base):
    async def test_session_info_first_defers_until_audiostreams_arrives(self):
        task = await self.begin()
        with self.assertLogs(live_capture.logger, level="WARNING") as cm:
            await self.send(session_info())
        self.assertEqual(self.popen_cmds, [])
        self.assertTrue(any("AudioStreams" in line for line in cm.output))
        await self.send(audio_streams(stream("en", SIM)))
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.send(audio_streams(stream("en", SIM2)))
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)

    async def test_audiostreams_first_then_session_info_starts_immediately(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)))
        self.assertEqual(self.popen_cmds, [])
        await self.send(session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)

    async def test_audiostreams_without_session_info_never_starts_audio(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)))
        self.assertEqual(self.popen_cmds, [])
        await self.end(task)

    async def test_no_start_when_session_ends_before_the_url_arrives(self):
        task = await self.begin()
        await self.send(session_info(), status("Ends"), audio_streams(stream("en", SIM)))
        self.assertEqual(self.popen_cmds, [])
        await self.end(task)

    async def test_no_start_when_session_finalised_before_the_url_arrives(self):
        task = await self.begin()
        await self.send(session_info(), status("Finalised"), audio_streams(stream("en", SIM)))
        self.assertEqual(self.popen_cmds, [])
        await self.end(task)

    async def test_audio_disabled_for_session_type_never_starts_on_late_url(self):
        self.flags["audio.race"] = False
        task = await self.begin()
        await self.send(session_info(), audio_streams(stream("en", SIM)))
        self.assertEqual(self.popen_cmds, [])
        await self.end(task)


class StaleWatchdogRestart(Base):
    async def test_restart_reuses_the_learned_url(self):
        self.flags["liveCapture.audioWatchdog.staleSeconds"] = 1
        self.flags["liveCapture.audioWatchdog.checkIntervalSeconds"] = 1
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.wait_for(lambda: len(self.popen_cmds) >= 2, timeout=15)
        self.assertGreaterEqual(len(self.popen_cmds), 2)
        self.assertEqual(set(self.ffmpeg_inputs()), {SIM})
        await self.end(task)


class PerCaptureReset(Base):
    async def test_second_capture_forgets_the_previous_url(self):
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)
        second_cache = self.root / "capture2"
        second_cache.mkdir()
        task2 = await self.begin(sid="sid2", cache=second_cache)
        await self.send(session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.send(audio_streams(stream("en", SIM2)))
        self.assertEqual(self.ffmpeg_inputs(), [SIM, SIM2])
        await self.end(task2)


class SettingRemoved(Base):
    async def test_endpoint_setting_has_no_effect_on_the_url(self):
        self.flags["endpoints.rdioAudioUrl"] = "http://override.local/x.m3u8"
        task = await self.begin()
        await self.send(audio_streams(stream("en", SIM)), session_info())
        self.assertEqual(self.ffmpeg_inputs(), [SIM])
        await self.end(task)

    async def test_endpoint_setting_is_no_fallback_when_no_audiostreams_arrived(self):
        self.flags["endpoints.rdioAudioUrl"] = "http://override.local/x.m3u8"
        task = await self.begin()
        await self.send(session_info())
        self.assertEqual(self.popen_cmds, [])
        await self.end(task)

    def test_no_hard_coded_constant_or_setting_reader_remains(self):
        self.assertFalse(hasattr(LiveCaptureService, "_RDIO_AUDIO_URL"))
        self.assertFalse(hasattr(LiveCaptureService, "_rdio_audio_url"))

    def test_shipped_defaults_no_longer_carry_the_setting(self):
        self.assertNotIn("rdioAudioUrl", settings_store.DEFAULTS["endpoints"])
        raw = json.loads((Path(settings_store.__file__).parent / "defaults.json").read_text())
        self.assertNotIn("rdioAudioUrl", raw["endpoints"])
        self.assertNotIn("rainbowBase", raw["endpoints"])
        self.assertIn("forecastUrl", raw["weather"])

    def test_documentation_no_longer_lists_the_setting(self):
        doc = Path(__file__).resolve().parent.parent / "DOCUMENTATION.md"
        text = doc.read_text()
        self.assertNotIn("rdioAudioUrl", text)
        self.assertNotIn("endpoints.rainbowBase", text)


if __name__ == "__main__":
    unittest.main()
