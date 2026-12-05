import asyncio
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import websockets

from app.processing.message_bus import SessionMessageBus
from app.processing.processors import publisher_processor as pp
from app.processing.processors.publisher_processor import PublisherProcessor, feed_url

START = datetime(2026, 7, 3, 15, 30, 0, tzinfo=timezone.utc)
SESSION = Path("/data/cache/2026/Silverstone_2026-07-05/SprintQualifying")
HELLO = {"topic": "state:hello", "data": {"publisher_now": "2026-11-25T19:00:00+00:00", "tz": "UTC",
                                          "session_start": START.isoformat()}}
END = {"topic": "state:status", "data": {"finished": True, "feed": True}}


def at(ms):
    return START + timedelta(milliseconds=ms)


def batch(*rows):
    return {"topic": "batch", "data": [{"topic": t, "data": d, "offset_ms": o} for o, t, d in rows]}


def make(url="http://pub:1995", live=False):
    bus = SessionMessageBus()
    got = []
    bus.tap(lambda t, d, c: got.append((t, d, c)))
    proc = PublisherProcessor(bus, "qualifying", SESSION)
    return bus, proc, got


def started(live=False, url="http://127.0.0.1:1"):
    bus, proc, got = make()
    live_capture = mock.Mock()
    live_capture.is_capturing_path.return_value = live
    patches = [mock.patch.object(pp.settings, "get", return_value=url),
               mock.patch("app.services.live_capture.live_capture", live_capture)]
    return bus, proc, got, patches


def only(got, prefix):
    return [(t, d, c) for t, d, c in got if t.startswith(prefix)]


class Serve:
    def __init__(self, frames):
        self.frames = frames
        self.paths = []

    async def handler(self, ws):
        self.paths.append(ws.request.path)
        for f in self.frames:
            await ws.send(json.dumps(f))

    async def __aenter__(self):
        self.server = await websockets.serve(self.handler, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc):
        self.server.close()
        await self.server.wait_closed()


class Url(unittest.TestCase):
    def test_feed_url(self):
        self.assertEqual(feed_url("http://h:1995/", "2026_E_S", False),
                         "ws://h:1995/api/v1/publish/ws/2026_E_S?mode=feed&live=false")
        self.assertTrue(feed_url("https://h", "a b", True).startswith("wss://h/api/v1/publish/ws/a%20b"))
        self.assertTrue(feed_url("https://h", "a", True).endswith("live=true"))


class NoPublisher(unittest.IsolatedAsyncioTestCase):
    async def test_no_ds_url_means_idle(self):
        bus, proc, got, patches = started(url="")
        with patches[0], patches[1]:
            proc.subscribe()
        self.assertFalse(proc.pending_work)


class Emitting(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus, self.proc, self.got = make()
        self.bus.on_clock(self.proc._on_clock, priority=pp.CLOCK_PRIORITY)
        self.proc._on_frame(HELLO)

    async def test_entries_come_out_in_time_order_when_the_stream_clock_reaches_them(self):
        self.proc._on_frame(batch((5000, "driverDelta:1", 5), (2000, "lapPrediction:1", "p"), (9000, "driverDelta:1", 9)))
        self.bus.emit("Heartbeat", {}, at(1000))
        self.assertEqual([t for t, _, _ in self.got if t != "Heartbeat"], [])
        self.bus.emit("Heartbeat", {}, at(5000))
        self.assertEqual([(t, c) for t, _, c in self.got if t != "Heartbeat"],
                         [("lapPrediction:1", at(2000)), ("driverDelta:1", at(5000))])

    async def test_calibration_reaches_a_subscriber_before_the_position_that_needs_it(self):
        order = []
        self.bus.on("trackCalibration", lambda d, c: order.append("calibration"))
        self.bus.on("Position.z", lambda d, c: order.append("position"))
        self.proc._on_frame(batch((3000, "trackCalibration", {"scale": 1.0})))
        for ms in (2000, 4000):
            self.bus.emit("Position.z", {}, at(ms))
        self.assertEqual(order, ["calibration", "position", "position"])

    async def test_a_held_entry_reaches_a_subscriber_before_the_message_of_the_same_time(self):
        order = []
        self.bus.on("lapPrediction:1", lambda d, c: order.append("entry"))
        self.bus.on("Position.z", lambda d, c: order.append("position"))
        self.proc._on_frame(batch((3000, "lapPrediction:1", "p")))
        for ms in (2000, 3000):
            self.bus.emit("Position.z", {}, at(ms))
        self.assertEqual(order, ["position", "entry", "position"])

    async def test_session_end_flushes_what_is_left(self):
        self.proc._on_frame(batch((90000, "driverDelta:1", 1)))
        self.bus.emit("Heartbeat", {}, at(1000))
        self.assertEqual(only(self.got, "driverDelta"), [])
        self.proc.on_session_end(at(1000))
        self.assertEqual(len(only(self.got, "driverDelta")), 1)


class LateStart(unittest.IsolatedAsyncioTestCase):
    async def test_a_live_feed_that_connects_before_the_ds_has_posted_gets_its_start_in_a_start_frame(self):
        bus, proc, got = make()
        bus.on_clock(proc._on_clock, priority=pp.CLOCK_PRIORITY)
        proc._on_frame({"topic": "state:hello", "data": {"publisher_now": "2026-11-25T19:00:00+00:00", "tz": "UTC",
                                                         "session_start": None}})
        proc._on_frame({"topic": "state:start", "data": {"session_start": START.isoformat()}})
        proc._on_frame(batch((2000, "driverDelta:1", 2)))
        bus.emit("Heartbeat", {}, at(2500))
        self.assertEqual([(t, c) for t, _, c in only(got, "driverDelta")], [("driverDelta:1", at(2000))])


class Replay(unittest.IsolatedAsyncioTestCase):
    async def test_the_replay_waits_for_the_whole_session_then_emits_it_at_its_times(self):
        async with Serve([HELLO, batch((1000, "driverDelta:1", 1)), batch((9000, "driverDelta:1", 9)), END]) as srv:
            bus, proc, got, patches = started(url=f"http://127.0.0.1:{srv.port}")
            with patches[0], patches[1]:
                proc.subscribe()
            self.assertTrue(proc.pending_work)
            bus.emit("Heartbeat", {}, at(500))
            await asyncio.wait_for(proc.wait_pending(), 5)
            self.assertFalse(proc.pending_work)
            self.assertIn("mode=feed&live=false", srv.paths[0])
            bus.emit("Heartbeat", {}, at(1000))
            self.assertEqual([c for _, _, c in only(got, "driverDelta")], [at(1000)])
            bus.emit("Heartbeat", {}, at(60000))
            self.assertEqual(len(only(got, "driverDelta")), 2)

    async def test_a_live_session_never_waits(self):
        async with Serve([HELLO, END]) as srv:
            bus, proc, got, patches = started(live=True, url=f"http://127.0.0.1:{srv.port}")
            with patches[0], patches[1]:
                proc.subscribe()
            self.assertFalse(proc.pending_work)
            self.assertIn("live=true", proc._url)
            await asyncio.wait_for(proc._ended.wait(), 5)


class Loading(unittest.TestCase):
    def test_the_loader_builds_it_and_sees_it_as_a_waiting_processor(self):
        from app.processing.processor_loader import ProcessorContext, build
        from app.processing.processors.base import Processor
        proc = build(PublisherProcessor, ProcessorContext(SessionMessageBus(), "qualifying", SESSION, 2026))
        self.assertIsNotNone(proc)
        self.assertIsNot(type(proc).pending_work, Processor.pending_work)


if __name__ == "__main__":
    unittest.main()
