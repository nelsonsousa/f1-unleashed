import asyncio
import unittest
from unittest import mock

import httpx
from fastapi import FastAPI

from app.processing import headless as headless_module
from app.processing.headless import HeadlessProcessing
from app.routers import process as process_router


class FakeManager:
    def __init__(self, found=True):
        self._engines = {}
        self.found = found

    def _find_session_path(self, name):
        from pathlib import Path
        return Path("/data/cache/2026/Silverstone_2026-07-05/SprintQualifying") if self.found else None

    @staticmethod
    def _infer_session_type(path):
        return "qualifying"


class FakePre:
    release = None
    runs = []

    def __init__(self, path, session_type, scheduled_start_utc=None):
        self.session_type = session_type
        self._message_count = 0
        self.failed = False
        self.closed = False

    async def run(self, force=False):
        FakePre.runs.append(force)
        self._message_count = 5
        await FakePre.release.wait()

    def close(self):
        self.closed = True


class Process(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        FakePre.release = asyncio.Event()
        FakePre.runs = []
        for name, value in [("SessionPreProcessor", FakePre), ("load_session_info_from_live_jsonl", lambda p: {})]:
            patcher = mock.patch.object(headless_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.manager = FakeManager()
        self.headless = HeadlessProcessing(self.manager)
        patcher = mock.patch.object(process_router, "headless", self.headless)
        patcher.start()
        self.addCleanup(patcher.stop)
        app = FastAPI()
        app.include_router(process_router.router, prefix="/api/v1")
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ds")

    async def test_post_processes_with_no_client_and_status_reaches_complete(self):
        r = await self.client.post("/api/v1/livetiming/process/2026_Silverstone_2026-07-05_SprintQualifying")
        self.assertEqual(r.json()["state"], "running")
        await asyncio.sleep(0)
        mid = (await self.client.get("/api/v1/livetiming/process/2026_Silverstone_2026-07-05_SprintQualifying")).json()
        self.assertEqual((mid["state"], mid["messages"]), ("running", 5))
        FakePre.release.set()
        await asyncio.sleep(0.05)
        done = (await self.client.get("/api/v1/livetiming/process/2026_Silverstone_2026-07-05_SprintQualifying")).json()
        self.assertEqual((done["state"], done["messages"]), ("complete", 5))
        self.assertEqual(FakePre.runs, [True])

    async def test_unknown_session_is_404(self):
        self.manager.found = False
        r = await self.client.post("/api/v1/livetiming/process/nope")
        self.assertEqual(r.status_code, 404)

    async def test_session_open_in_an_engine_is_409(self):
        self.manager._engines["s"] = object()
        r = await self.client.post("/api/v1/livetiming/process/s")
        self.assertEqual(r.status_code, 409)

    async def test_status_of_a_session_never_processed_is_none(self):
        r = await self.client.get("/api/v1/livetiming/process/s")
        self.assertEqual(r.json()["state"], "none")

    async def test_a_failing_run_reports_failed(self):
        async def boom(self, force=False):
            raise RuntimeError("bad file")
        with mock.patch.object(FakePre, "run", boom):
            await self.client.post("/api/v1/livetiming/process/s")
            await asyncio.sleep(0.05)
        r = (await self.client.get("/api/v1/livetiming/process/s")).json()
        self.assertEqual((r["state"], r["error"]), ("failed", "bad file"))
