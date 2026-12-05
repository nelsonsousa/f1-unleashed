import asyncio
import json
import unittest
from unittest import mock

import websockets

from app.processing.processors import publisher_processor as pp
from tests.unit.test_publisher_processor import END, HELLO, batch, only, started

ROW_1 = (1000, "driverDelta:1", {"v": 1})
ROW_2 = (2000, "driverDelta:1", {"v": 2})


class Flaky:
    """Flaky."""

    def __init__(self, *scripts):
        self.scripts = list(scripts)
        self.connections = 0

    async def handler(self, ws):
        script = self.scripts[min(self.connections, len(self.scripts) - 1)]
        self.connections += 1
        for frame in script:
            if frame == "drop":
                await asyncio.sleep(0.05)
                ws.transport.abort()
                return
            if frame == "stay":
                await asyncio.sleep(30)
                return
            await ws.send(json.dumps(frame))

    async def __aenter__(self):
        self.server = await websockets.serve(self.handler, "127.0.0.1", 0)
        self.url = f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *exc):
        self.server.close(close_connections=True)
        await self.server.wait_closed()


class Reconnect(unittest.IsolatedAsyncioTestCase):
    async def run_against(self, server, live=False):
        bus, proc, got, patches = started(url=server.url)
        patches[1].new.is_capturing_path.return_value = live
        extra = [mock.patch.object(pp, "RECONNECT_DELAY_S", 0.01, create=True),
                 mock.patch.object(pp, "request_access_key", mock.AsyncMock(return_value=None), create=True)]
        for p in patches + extra:
            p.start()
            self.addCleanup(p.stop)
        proc.subscribe()
        return bus, proc, got

    async def test_a_dropped_feed_is_reconnected_and_resent_rows_are_not_applied_twice(self):
        async with Flaky([HELLO, batch(ROW_1), "drop"], [HELLO, batch(ROW_1, ROW_2), END]) as server:
            _, proc, got = await self.run_against(server)
            await asyncio.wait_for(proc.wait_pending(), 3)
            proc.on_session_end(None)
            self.assertEqual(server.connections, 2)
            self.assertEqual([d["v"] for _, d, _ in only(got, "driverDelta")], [1, 2])

    async def test_a_replay_gives_up_after_repeated_failures_instead_of_waiting_for_ever(self):
        async with Flaky([HELLO, "drop"]) as server:
            _, proc, _ = await self.run_against(server)
            await asyncio.wait_for(proc.wait_pending(), 5)
            self.assertGreater(server.connections, 2)
            self.assertLess(server.connections, 10)

    async def test_close_stops_the_feed_and_its_retries(self):
        async with Flaky([HELLO, "drop"]) as server:
            _, proc, _ = await self.run_against(server, live=True)
            await asyncio.sleep(0.4)
            proc.close()
            await asyncio.sleep(0.3)
            before = server.connections
            await asyncio.sleep(0.8)
            self.assertEqual(server.connections, before)
