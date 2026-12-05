import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import main
from app.services import document_service


YEAR = 2026
KEY = "2026-09-06_Monza"
EVENT = "Italian Grand Prix"


def _build_messages(sent):
    return [m for m in sent if m.get("topic") == "trackMapBuild"]


def _isolate_catalog(case):
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    cache = Path(tmp.name) / "cache"
    for target in (main, document_service):
        p = mock.patch.object(target, "CACHE_DIR", cache)
        p.start()
        case.addCleanup(p.stop)


class TrackBuildBroadcastTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        _isolate_catalog(self)
        self.sent = []
        main._track_map_builds.clear()

        async def fake_broadcast(year, cache_key, message):
            self.assertEqual((year, cache_key), (YEAR, KEY))
            self.sent.append(message)

        patcher = mock.patch.object(
            main.session_manager, "broadcast_for_event", side_effect=fake_broadcast)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(main._track_map_builds.clear)
        self.addCleanup(main._track_map_build_errors.clear)
        self.addCleanup(main._track_map_build_failed_at.clear)

    async def _run(self, outcome=None, error=None, gate=None):
        async def fake_build(year, event_name):
            if gate is not None:
                await gate.wait()
            if error is not None:
                raise error
            return outcome

        with mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            task = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            result = await task
        return result

    async def test_start_then_clear_on_success(self):
        await self._run(outcome="built")
        states = [m["data"]["state"] for m in _build_messages(self.sent)]
        self.assertEqual(states, ["building", "idle"])
        topics = [m["topic"] for m in self.sent]
        self.assertLess(topics.index("trackMapBuild"), topics.index("trackGeometry"))
        self.assertIn("trackGeometry", topics)

    async def test_start_then_failed_with_one_line_message_on_build_failed(self):
        main._track_map_build_errors.clear()
        await self._run(outcome="build_failed")
        msgs = _build_messages(self.sent)
        self.assertEqual([m["data"]["state"] for m in msgs], ["building", "failed"])
        self.assertNotIn("message", msgs[-1]["data"])
        self.assertNotIn("trackGeometry", [m["topic"] for m in self.sent])

    async def test_start_then_failed_when_build_raises(self):
        result = await self._run(error=RuntimeError("boom"))
        self.assertEqual(result, "build_failed")
        msgs = _build_messages(self.sent)
        self.assertEqual([m["data"]["state"] for m in msgs], ["building", "failed"])
        self.assertNotIn("message", msgs[-1]["data"])

    async def test_start_then_clear_when_no_document(self):
        await self._run(outcome="no_document")
        states = [m["data"]["state"] for m in _build_messages(self.sent)]
        self.assertEqual(states, ["building", "idle"])
        self.assertNotIn("trackGeometry", [m["topic"] for m in self.sent])

    async def test_building_is_sent_before_the_build_runs(self):
        gate = asyncio.Event()
        with mock.patch.object(main, "_run_track_map_build") as run_mock:
            async def fake_build(year, event_name):
                await gate.wait()
                return "built"
            run_mock.side_effect = fake_build
            task = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            for _ in range(5):
                await asyncio.sleep(0)
            states_while_running = [m["data"]["state"] for m in _build_messages(self.sent)]
            gate.set()
            await task
        self.assertEqual(states_while_running, ["building"])

    async def test_second_caller_joins_without_a_second_building_message(self):
        gate = asyncio.Event()

        async def fake_build(year, event_name):
            await gate.wait()
            return "built"

        with mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            first = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            await asyncio.sleep(0)
            second = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            self.assertIs(first, second)
            gate.set()
            await first
        states = [m["data"]["state"] for m in _build_messages(self.sent)]
        self.assertEqual(states, ["building", "idle"])

    async def test_failing_broadcast_never_stops_the_build_or_the_clear(self):
        calls = []

        async def flaky_broadcast(year, cache_key, message):
            calls.append(message)
            if message.get("topic") == "trackMapBuild" and message["data"]["state"] == "building":
                raise ConnectionError("client gone")

        with mock.patch.object(main.session_manager, "broadcast_for_event",
                               side_effect=flaky_broadcast):
            result = await self._run(outcome="built")
        self.assertEqual(result, "built")
        states = [m["data"]["state"] for m in _build_messages(calls)]
        self.assertEqual(states, ["building", "idle"])

    async def test_cancelled_build_clears_the_overlay(self):
        gate = asyncio.Event()

        async def fake_build(year, event_name):
            await gate.wait()
            return "built"

        with mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            task = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            for _ in range(5):
                await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        states = [m["data"]["state"] for m in _build_messages(self.sent)]
        self.assertEqual(states, ["building", "idle"])


class _FakeEngine:
    def __init__(self):
        self.removed = []

    async def add_client(self, ws, start_at_zero=False):
        await asyncio.sleep(0.2)
        raise ValueError("engine still preprocessing")

    def remove_client(self, client_id):
        self.removed.append(client_id)

    async def handle_command(self, cmd):
        return None


class _Running:
    def done(self):
        return False


class _Finished:
    def done(self):
        return True


class LateClientReplayTest(unittest.TestCase):

    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.routers import livetiming_stream

        self.stream = livetiming_stream
        self.engine = _FakeEngine()

        async def fake_get_or_create(name, live=False):
            return self.engine

        async def no_cleanup(name, delay=30.0):
            return None

        for p in (
            mock.patch.object(self.stream.session_manager, "get_or_create",
                              side_effect=fake_get_or_create),
            mock.patch.object(self.stream, "_trigger_track_map_on_demand"),
            mock.patch.object(self.stream, "_delayed_cleanup", side_effect=no_cleanup),
        ):
            p.start()
            self.addCleanup(p.stop)
        main._track_map_builds.clear()
        self.addCleanup(main._track_map_builds.clear)
        app = FastAPI()
        app.include_router(self.stream.router)
        self.client = TestClient(app)
        self.path = f"/livetiming/ws/{YEAR}_{KEY}_Practice1"

    def _first_frame(self, path=None):
        with self.client.websocket_connect(path or self.path) as ws:
            return ws.receive_text()

    def test_client_connecting_during_a_build_gets_the_building_state_first(self):
        main._track_map_builds[f"{YEAR}|{KEY}"] = _Running()
        frame = json.loads(self._first_frame())
        self.assertEqual(frame, {"topic": "trackMapBuild", "data": {"state": "building"}})

    def test_client_connecting_without_a_build_gets_no_building_frame(self):
        async def boom(name, live=False):
            raise ValueError("Session not found")

        with mock.patch.object(self.stream.session_manager, "get_or_create", side_effect=boom):
            frame = json.loads(self._first_frame())
        self.assertEqual(frame["topic"], "error")

    def test_finished_task_left_in_the_registry_sends_no_building_frame(self):
        async def boom(name, live=False):
            raise ValueError("Session not found")

        main._track_map_builds[f"{YEAR}|{KEY}"] = _Finished()
        with mock.patch.object(self.stream.session_manager, "get_or_create", side_effect=boom):
            frame = json.loads(self._first_frame())
        self.assertEqual(frame["topic"], "error")

    def test_unparseable_session_id_sends_no_building_frame(self):
        async def boom(name, live=False):
            raise ValueError("Session not found")

        main._track_map_builds[f"{YEAR}|{KEY}"] = _Running()
        with mock.patch.object(self.stream.session_manager, "get_or_create", side_effect=boom):
            frame = json.loads(self._first_frame("/livetiming/ws/not-a-session"))
        self.assertEqual(frame["topic"], "error")

    def test_track_map_build_running_reflects_the_registry(self):
        self.assertFalse(main.track_map_build_running(YEAR, KEY))
        main._track_map_builds[f"{YEAR}|{KEY}"] = _Running()
        self.assertTrue(main.track_map_build_running(YEAR, KEY))
        main._track_map_builds[f"{YEAR}|{KEY}"] = _Finished()
        self.assertFalse(main.track_map_build_running(YEAR, KEY))


class _GapEngine:
    def __init__(self):
        self.clients = []
        self.hold = None

    async def add_client(self, ws, start_at_zero=False):
        self.clients.append(ws)
        if self.hold is not None:
            await self.hold.wait()
        return len(self.clients)

    def remove_client(self, client_id):
        return None

    async def handle_command(self, cmd):
        return None


class _FakeWS:
    def __init__(self):
        self.sent = []
        self.closed = asyncio.Event()

    async def accept(self):
        return None

    async def send_text(self, text):
        self.sent.append(json.loads(text))

    async def receive_text(self):
        from starlette.websockets import WebSocketDisconnect
        await self.closed.wait()
        raise WebSocketDisconnect()

    async def close(self):
        self.closed.set()

    def states(self):
        return [m["data"]["state"] for m in self.sent if m["topic"] == "trackMapBuild"]


class BuildEndsBeforeRegistrationTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        _isolate_catalog(self)
        from app.routers import livetiming_stream
        self.stream = livetiming_stream
        self.engine = _GapEngine()
        self.path = f"{YEAR}_{KEY}_Practice1"
        main._track_map_builds.clear()
        self.addCleanup(main._track_map_builds.clear)

        async def deliver(year, cache_key, message):
            for ws in list(self.engine.clients):
                await ws.send_text(json.dumps(message))

        async def no_cleanup(name, delay=30.0):
            return None

        for p in (
            mock.patch.object(main.session_manager, "broadcast_for_event", side_effect=deliver),
            mock.patch.object(self.stream, "_trigger_track_map_on_demand"),
            mock.patch.object(self.stream, "_delayed_cleanup", side_effect=no_cleanup),
        ):
            p.start()
            self.addCleanup(p.stop)

    async def _connect(self, get_or_create):
        ws = _FakeWS()
        with mock.patch.object(self.stream.session_manager, "get_or_create",
                               side_effect=get_or_create):
            route = asyncio.create_task(self.stream.websocket_session(ws, self.path))
            for _ in range(50):
                await asyncio.sleep(0.01)
            ws.closed.set()
            await route
        return ws

    async def _start_gated_build(self, fake_build):
        gate = asyncio.Event()

        async def run(year, event_name):
            await gate.wait()
            return await fake_build()

        patcher = mock.patch.object(main, "_run_track_map_build", side_effect=run)
        patcher.start()
        self.addCleanup(patcher.stop)
        task = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
        await asyncio.sleep(0)
        return gate, task

    async def _assert_cleared_when_the_build_ends_in_the_gap(self, fake_build):
        gate, task = await self._start_gated_build(fake_build)

        async def get_or_create(name, live=False):
            gate.set()
            await task
            return self.engine

        ws = await self._connect(get_or_create)
        self.assertEqual(ws.states()[0], "building")
        self.assertEqual(ws.states()[-1], "idle")

    async def test_no_document_in_the_gap_still_clears_the_client(self):
        async def outcome():
            return "no_document"
        await self._assert_cleared_when_the_build_ends_in_the_gap(outcome)

    async def test_failure_in_the_gap_still_clears_the_client(self):
        async def outcome():
            raise RuntimeError("boom")
        await self._assert_cleared_when_the_build_ends_in_the_gap(outcome)

    async def test_success_in_the_gap_still_clears_the_client(self):
        async def outcome():
            return "built"
        await self._assert_cleared_when_the_build_ends_in_the_gap(outcome)

    async def test_clear_in_the_gap_does_not_wait_for_a_slow_add_client(self):
        async def outcome():
            return "no_document"
        gate, task = await self._start_gated_build(outcome)
        self.engine.hold = asyncio.Event()

        async def get_or_create(name, live=False):
            gate.set()
            await task
            return self.engine

        ws = _FakeWS()
        with mock.patch.object(self.stream.session_manager, "get_or_create",
                               side_effect=get_or_create):
            route = asyncio.create_task(self.stream.websocket_session(ws, self.path))
            for _ in range(30):
                await asyncio.sleep(0.01)
            states_while_add_client_is_blocked = ws.states()
            self.engine.hold.set()
            ws.closed.set()
            await route
        self.assertEqual(states_while_add_client_is_blocked, ["building", "idle"])

    async def test_reconnect_after_the_build_ended_with_a_reused_engine_is_cleared(self):
        async def get_or_create(name, live=False):
            return self.engine

        ws = await self._connect(get_or_create)
        self.assertEqual(ws.states(), ["idle"])

    async def _frames_while_add_client_is_blocked(self, get_or_create):
        self.engine.hold = asyncio.Event()
        ws = _FakeWS()
        with mock.patch.object(self.stream.session_manager, "get_or_create",
                               side_effect=get_or_create):
            route = asyncio.create_task(self.stream.websocket_session(ws, self.path))
            try:
                for _ in range(30):
                    await asyncio.sleep(0.01)
                frames = [m["topic"] + ":" + str(m["data"].get("state")) for m in ws.sent]
            finally:
                self.engine.hold.set()
                ws.closed.set()
                await asyncio.wait_for(route, timeout=5)
        return frames

    async def test_client_after_the_build_ended_is_sent_no_building_while_add_client_blocks(self):
        async def get_or_create(name, live=False):
            return self.engine

        frames = await self._frames_while_add_client_is_blocked(get_or_create)
        self.assertNotIn("trackMapBuild:building", frames)

    async def test_client_during_a_running_build_has_building_while_add_client_blocks(self):
        async def outcome():
            return "built"
        await self._start_gated_build(outcome)

        async def get_or_create(name, live=False):
            return self.engine

        frames = await self._frames_while_add_client_is_blocked(get_or_create)
        self.assertEqual(frames, ["trackMapBuild:building"])

    async def test_a_build_still_running_after_the_engine_is_ready_is_not_cleared(self):
        async def outcome():
            return "built"
        gate, task = await self._start_gated_build(outcome)

        async def get_or_create(name, live=False):
            return self.engine

        ws = await self._connect(get_or_create)
        self.assertEqual(ws.states(), ["building"])
        gate.set()
        await task
        self.assertEqual(ws.states(), ["building", "idle"])

    async def test_a_build_that_starts_in_the_gap_is_announced(self):
        async def outcome():
            return "built"

        async def get_or_create(name, live=False):
            await self._start_gated_build(outcome)
            return self.engine

        ws = await self._connect(get_or_create)
        self.assertEqual(ws.states(), ["building"])

    async def test_an_unparseable_session_id_gets_no_build_state(self):
        async def get_or_create(name, live=False):
            return self.engine

        ws = _FakeWS()
        with mock.patch.object(self.stream.session_manager, "get_or_create",
                               side_effect=get_or_create):
            route = asyncio.create_task(self.stream.websocket_session(ws, "not-a-session"))
            for _ in range(20):
                await asyncio.sleep(0.01)
            ws.closed.set()
            await route
        self.assertEqual(ws.sent, [])


class BuildCancellationTest(unittest.IsolatedAsyncioTestCase):

    def setUp(self):
        _isolate_catalog(self)
        self.events = []
        self.block_on = None
        self.release = asyncio.Event()
        main._track_map_builds.clear()
        self.addCleanup(main._track_map_builds.clear)
        self.addCleanup(main._track_map_build_errors.clear)
        self.addCleanup(main._track_map_build_failed_at.clear)

        async def broadcast(year, cache_key, message):
            if message.get("topic") != "trackMapBuild":
                return
            state = message["data"]["state"]
            if state == self.block_on:
                self.block_on = None
                self.events.append((state + "-started", main.track_map_build_running(YEAR, KEY)))
                await self.release.wait()
            self.events.append((state, main.track_map_build_running(YEAR, KEY)))

        patcher = mock.patch.object(
            main.session_manager, "broadcast_for_event", side_effect=broadcast)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def _settle(self):
        for _ in range(10):
            await asyncio.sleep(0)

    async def _cancel_while(self, block_on, outcome="built"):
        gate = asyncio.Event()

        async def fake_build(year, event_name):
            await gate.wait()
            return outcome

        self.block_on = block_on
        with mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            task = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            await self._settle()
            gate.set()
            await self._settle()
            task.cancel()
            self.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        return [e for e in self.events if not e[0].endswith("-started")]

    async def test_build_is_out_of_the_running_list_before_idle_is_emitted_on_cancel(self):
        gate = asyncio.Event()

        async def fake_build(year, event_name):
            await gate.wait()

        with mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            task = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            await self._settle()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.events, [("building", True), ("idle", False)])

    async def test_cancel_during_the_building_frame_still_clears(self):
        self.block_on = "building"
        gate = asyncio.Event()

        async def fake_build(year, event_name):
            await gate.wait()

        with mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            task = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            await self._settle()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(self.events[-1], ("idle", False))
        self.assertFalse(main.track_map_build_running(YEAR, KEY))

    async def test_cancel_during_the_closing_frame_still_clears(self):
        events = await self._cancel_while("idle")
        self.assertEqual(events[-1], ("idle", False))
        self.assertFalse(main.track_map_build_running(YEAR, KEY))

    async def test_cancel_during_the_failed_frame_still_clears(self):
        events = await self._cancel_while("failed", outcome="build_failed")
        self.assertEqual(events[-1], ("idle", False))
        self.assertFalse(main.track_map_build_running(YEAR, KEY))

    async def test_registry_entry_of_a_newer_build_is_not_removed_by_an_older_one(self):
        gate = asyncio.Event()

        async def fake_build(year, event_name):
            await gate.wait()
            return "no_document"

        with mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            older = main.get_or_start_track_map_build(YEAR, EVENT, KEY)
            await self._settle()
            newer = mock.Mock()
            newer.done.return_value = False
            main._track_map_builds[f"{YEAR}|{KEY}"] = newer
            gate.set()
            await older
        self.assertIs(main._track_map_builds.get(f"{YEAR}|{KEY}"), newer)


class FailureNoticeLeaksNothingTest(unittest.IsolatedAsyncioTestCase):

    async def test_failed_frame_carries_no_server_text_and_the_detail_is_logged(self):
        _isolate_catalog(self)
        sent = []
        main._track_map_builds.clear()
        self.addCleanup(main._track_map_builds.clear)
        self.addCleanup(main._track_map_build_errors.clear)
        self.addCleanup(main._track_map_build_failed_at.clear)

        async def broadcast(year, cache_key, message):
            sent.append(message)

        async def fake_build(year, event_name):
            raise OSError("/home/agent/secret/doc.pdf not readable")

        with mock.patch.object(main.session_manager, "broadcast_for_event",
                               side_effect=broadcast), \
                mock.patch.object(main, "_run_track_map_build", side_effect=fake_build):
            with self.assertLogs(main.logger, level="ERROR") as logs:
                await main.get_or_start_track_map_build(YEAR, EVENT, KEY)
        self.assertNotIn("/home/agent", json.dumps(sent))
        failed = [m for m in sent if m["topic"] == "trackMapBuild"][-1]
        self.assertEqual(failed["data"], {"state": "failed"})
        self.assertIn("/home/agent/secret/doc.pdf", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
