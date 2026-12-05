"""977 audio stops post finalised."""
import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app import main
from app import settings as settings_store
from app.services import live_capture
from app.services.live_capture import LiveCaptureService

URL = "https://rdio.formula1.com/rdio-prod/livetimingts/hls.m3u8"
EVENT = "Singapore Grand Prix"
STYPE = "Sprint Qualifying"
BASE = datetime(2026, 10, 9, 12, 0, 0, tzinfo=timezone.utc)
real_sleep = asyncio.sleep
MIN = 60


class VirtualClock:
    def __init__(self):
        self.t = 1000.0
        self.t0 = self.t
        self._sleepers = []

    def monotonic(self):
        return self.t

    def wall(self):
        return BASE + timedelta(seconds=self.t - self.t0)

    async def sleep(self, delay, *a):
        if delay <= 0:
            await real_sleep(0)
            return
        fut = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.t + delay, fut))
        await fut

    async def advance(self, seconds):
        target = self.t + seconds
        while True:
            due = sorted((w for w in self._sleepers if w[0] <= target),
                         key=lambda w: w[0])
            if not due:
                break
            self._sleepers.remove(due[0])
            wake, fut = due[0]
            self.t = max(self.t, wake)
            if not fut.done():
                fut.set_result(None)
            await real_sleep(0.002)
        self.t = target
        await self.settle()

    @staticmethod
    async def settle():
        for _ in range(4):
            await real_sleep(0.01)


def clocked_datetime(clock):
    class ClockedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            w = clock.wall()
            return w if tz is not None else w.replace(tzinfo=None)
    return ClockedDatetime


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


class FakeResp:
    def __init__(self, status, payload=None):
        self.status = status
        self._payload = payload or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self):
        return self._payload


class FakeHttp:
    def __init__(self, live_resp):
        self._live = live_resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def get(self, url):
        return self._live if "live-session" in url else FakeResp(404)


def timing(topic, data):
    return {"type": "timing", "topic": topic, "data": data}


def status(name):
    return timing("SessionStatus", {"Status": name})


DISCONNECT = {"type": "status", "status": "disconnected"}


def session_info(start_local):
    return timing("SessionInfo", {"StartDate": start_local, "GmtOffset": "00:00:00"})


class Base(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache = Path(self._tmp.name)
        self.svc = LiveCaptureService(cache_dir=self._tmp.name)
        self.svc._SIGNALR_CHECK_S = 600
        self.clock = VirtualClock()
        self.flags = {
            "liveCapture.audioWatchdog.checkIntervalSeconds": 600,
        }
        self.starts = []
        self.stops = []
        self.analysis = []
        self.signalr = None
        self.monitor_task = None
        self.capture_stop = mock.AsyncMock()
        self.client_session = mock.MagicMock(return_value=FakeHttp(FakeResp(200, {
            "event_name": EVENT, "session_type": STYPE,
            "location": "Singapore", "session_name": STYPE})))

        async def fake_analysis(cp):
            self.analysis.append(cp)

        def fake_stop_audio(cp):
            self.stops.append(self.clock.t)
            self.svc._audio_url = None
            self.svc._audio_process = None

        fake_time = mock.Mock(wraps=live_capture.time)
        fake_time.monotonic = self.clock.monotonic
        fake_time.time = lambda: self.clock.wall().timestamp()
        dt = clocked_datetime(self.clock)

        orig_active = dict(main._active_live_capture)
        self.addCleanup(main._active_live_capture.update, orig_active)
        main._active_live_capture.update(
            {"session_id": None, "event_name": None, "session_type": None})
        sent = set(main._sent_notifications)
        self.addCleanup(lambda: (main._sent_notifications.clear(),
                                 main._sent_notifications.update(sent)))

        for p in (
            mock.patch.object(live_capture, "F1SignalRClient", self._make_signalr),
            mock.patch.object(live_capture, "datetime", dt),
            mock.patch.object(live_capture, "time", fake_time),
            mock.patch.object(live_capture, "run_end_of_session_analysis", fake_analysis),
            mock.patch.object(settings_store, "get", self._get),
            mock.patch.object(self.svc, "_start_audio",
                              lambda *a, **k: self.starts.append((self.clock.t, a))),
            mock.patch.object(self.svc, "_stop_audio", fake_stop_audio),
            mock.patch.object(self.svc, "stop", self.capture_stop),
            mock.patch.object(self.svc, "start_live",
                              mock.AsyncMock(return_value=("sid1", True))),
            mock.patch.object(live_capture.asyncio, "sleep", self.clock.sleep),
            mock.patch.object(main, "live_capture", self.svc),
            mock.patch.object(main, "datetime", dt),
            mock.patch.object(main, "radar_capture",
                              mock.MagicMock(active=False, active_key=None)),
            mock.patch.object(main, "forecast_capture",
                              mock.MagicMock(active=False, active_key=None)),
            mock.patch.object(main, "_ensure_track_map_on_demand", mock.AsyncMock()),
            mock.patch("aiohttp.ClientSession", self.client_session),
        ):
            p.start()
            self.addCleanup(p.stop)

    def _get(self, path, default=None):
        if path in self.flags:
            return self.flags[path]
        if path.startswith("scheduler."):
            return {
                "serverReadyGraceSeconds": 0,
                "scheduleRefreshIntervalSeconds": 3600,
                "pollDefaultSeconds": 60,
                "pollImminentSeconds": 60,
                "pollNearSeconds": 60,
                "pollErrorRecoverySeconds": 60,
            }.get(path.split(".", 1)[1], default)
        if path.startswith("ntfy."):
            return False
        return default

    def _make_signalr(self, **kw):
        self.signalr = FakeSignalR()
        return self.signalr

    async def begin(self, sid="sid1", session_type=STYPE):
        self.svc._captures[sid] = {
            "status": live_capture.CaptureStatus.CONNECTING, "cache_path": self.cache,
            "message_count": 0, "error": None, "session_type": session_type,
        }
        main._active_live_capture.update(
            {"session_id": sid, "event_name": EVENT, "session_type": STYPE})
        task = asyncio.create_task(self.svc._capture_loop(sid, self.cache))
        self.addCleanup(self._cancel, task)
        await self.clock.settle()
        return task

    async def start_monitor(self):
        self.monitor_task = asyncio.create_task(main.live_session_monitor())
        self.addCleanup(self._cancel, self.monitor_task)
        await self.clock.settle()

    @staticmethod
    def _cancel(task):
        if not task.done():
            task.cancel()

    async def send(self, *messages):
        for m in messages:
            self.signalr.queue.put_nowait(m)
        await self.clock.settle()

    def simulate_audio_running(self):
        self.svc._audio_url = URL
        self.svc._audio_process = mock.Mock(poll=lambda: None)

    def capture(self, sid="sid1"):
        return self.svc._captures[sid]

    async def running_capture(self):
        task = await self.begin()
        self.simulate_audio_running()
        await self.start_monitor()
        return task


if __name__ == "__main__":
    unittest.main()
