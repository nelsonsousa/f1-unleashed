import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from app.routers import livetiming


class _Req:
    def __init__(self, range_header=None, disconnect_after=None):
        self.headers = {"range": range_header} if range_header else {}
        self._n = 0
        self._disc = disconnect_after

    async def is_disconnected(self):
        self._n += 1
        return self._disc is not None and self._n > self._disc


class HoldUntilBytesTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.seg = self.dir / "commentary.aac"
        self.seg.write_bytes(b"x" * 100)

    def _hold(self, req, start, wait):
        return asyncio.run(livetiming._hold_until_bytes(req, self.dir, [self.seg], start, wait))

    def test_range_start_parses_open_and_closed_ranges(self):
        self.assertEqual(livetiming._range_start(_Req("bytes=100-")), 100)
        self.assertEqual(livetiming._range_start(_Req("bytes=100-199")), 100)
        self.assertIsNone(livetiming._range_start(_Req()))

    def test_returns_immediately_when_data_already_past_start(self):
        t = time.monotonic()
        self._hold(_Req("bytes=50-"), 50, 5)
        self.assertLess(time.monotonic() - t, 0.5)

    def test_holds_until_timeout_when_no_growth(self):
        t = time.monotonic()
        self._hold(_Req("bytes=100-"), 100, 0.3)
        self.assertGreaterEqual(time.monotonic() - t, 0.28)
        self.assertLess(time.monotonic() - t, 1.5)

    def test_releases_as_soon_as_the_file_grows(self):
        async def run():
            async def grow():
                await asyncio.sleep(0.3)
                with open(self.seg, "ab") as f:
                    f.write(b"y" * 20)
            g = asyncio.create_task(grow())
            t = time.monotonic()
            await livetiming._hold_until_bytes(_Req("bytes=100-"), self.dir, [self.seg], 100, 5)
            took = time.monotonic() - t
            await g
            return took
        took = asyncio.run(run())
        self.assertGreaterEqual(took, 0.28)
        self.assertLess(took, 0.6)

    def test_stops_holding_when_client_disconnects(self):
        t = time.monotonic()
        self._hold(_Req("bytes=100-", disconnect_after=3), 100, 5)
        self.assertLess(time.monotonic() - t, 1.0)

    def test_picks_up_a_rotated_segment(self):
        async def run():
            async def rotate():
                await asyncio.sleep(0.2)
                (self.dir / "commentary.001.aac").write_bytes(b"z" * 10)
                self.seg.write_bytes(b"x" * 100 + b"y" * 10)
            g = asyncio.create_task(rotate())
            out = await livetiming._hold_until_bytes(_Req("bytes=100-"), self.dir, [self.seg], 100, 5)
            await g
            return out
        out = asyncio.run(run())
        self.assertGreater(livetiming._segments_total(out), 100)
