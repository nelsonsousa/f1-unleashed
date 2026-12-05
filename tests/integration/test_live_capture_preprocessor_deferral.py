import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from app.services import live_capture as live_capture_module
from app.services.live_capture import LiveCaptureService, CaptureStatus


class _FakeSignalRClient:
    """Fake signal rclient."""

    def __init__(self, cache_path, timeout, is_race=None):
        self.cache_path = cache_path
        self.timeout = timeout
        self.is_race = is_race
        self.message_count = 0
        self.is_alive = True
        self.queue: asyncio.Queue = asyncio.Queue()

    def start(self, loop):
        return self.queue

    def stop(self):
        pass


class _SpyPreProcessor:
    """Spy pre processor."""

    calls: list = []

    def __init__(self, session_path, session_type, *, scheduled_start_utc=None):
        self.session_path = session_path
        self.session_type = session_type
        self.scheduled_start_utc = scheduled_start_utc
        self._stop_event = asyncio.Event()
        type(self).calls.append(
            {"session_path": session_path, "session_type": session_type,
             "scheduled_start_utc": scheduled_start_utc})

    async def run(self, tail_follow=False, **kwargs):
        await self._stop_event.wait()

    async def stop(self):
        self._stop_event.set()

    def close(self):
        pass


class _Harness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.cache_path = self.root / "2026" / "01_Test_GP" / "9999_Race"
        self.cache_path.mkdir(parents=True)
        _SpyPreProcessor.calls = []

    def _make_service(self) -> LiveCaptureService:
        service = LiveCaptureService(cache_dir=str(self.root))
        service._start_audio = lambda *a, **k: None
        return service

    async def _run_capture_to_completion(self, service, queue: asyncio.Queue,
                                          session_id: str = "test-session",
                                          session_type: str = "race",
                                          constructed_clients: list = None):
        service._captures[session_id] = {
            "status": CaptureStatus.CONNECTING,
            "cache_path": self.cache_path,
            "message_count": 0,
            "error": None,
            "session_type": session_type,
        }

        def _build_client(cache_path, timeout, is_race=None, scheduled_window=None):
            client = _FakeClientWithQueue(queue, is_race=is_race)
            if constructed_clients is not None:
                constructed_clients.append(client)
            return client

        with mock.patch.object(live_capture_module, "F1SignalRClient", _build_client), \
             mock.patch.object(live_capture_module, "SessionPreProcessor", _SpyPreProcessor):
            await asyncio.wait_for(
                service._capture_loop(session_id, self.cache_path), timeout=5.0)


class _FakeClientWithQueue(_FakeSignalRClient):
    """Fake client with queue."""

    def __init__(self, queue: asyncio.Queue, is_race=None):
        self.is_race = is_race
        self.message_count = 0
        self.is_alive = True
        self.queue = queue


def _session_info_message(start_date: str, gmt_offset: str) -> dict:
    return {
        "type": "timing",
        "topic": "SessionInfo",
        "data": {"StartDate": start_date, "GmtOffset": gmt_offset, "Path": "2026/foo/"},
    }


_DISCONNECT = {"type": "status", "status": "disconnected"}


class NormalPathDeferredConstruction(_Harness):
    async def test_construction_deferred_until_sessioninfo_and_real_schedule_reaches_constructor(self):
        (self.cache_path / "live.jsonl").write_text(
            json.dumps({"Type": "SessionInfo", "DateTime": "2026-07-18T09:00:00.000Z",
                        "Json": {}}) + "\n")

        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait(_session_info_message("2026-07-18T10:00:00", "+01:00:00"))
        queue.put_nowait(_DISCONNECT)

        service = self._make_service()
        await self._run_capture_to_completion(service, queue)

        self.assertEqual(len(_SpyPreProcessor.calls), 1,
                          "SessionPreProcessor must be constructed exactly once")
        call = _SpyPreProcessor.calls[0]
        self.assertEqual(call["session_path"], self.cache_path)
        expected = datetime(2026, 7, 18, 9, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(call["scheduled_start_utc"], expected,
                          "the REAL scheduled_start_utc parsed from SessionInfo's own "
                          "in-memory data must reach the constructor, not None")

    async def test_future_scheduled_start_schedules_a_delayed_audio_task(self):
        (self.cache_path / "live.jsonl").write_text(
            json.dumps({"Type": "SessionInfo", "DateTime": "2026-07-18T09:00:00.000Z",
                        "Json": {}}) + "\n")

        future_local = (datetime.now(timezone.utc) + timedelta(minutes=30)).replace(microsecond=0)
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait(_session_info_message(future_local.strftime("%Y-%m-%dT%H:%M:%S"), "+00:00:00"))
        queue.put_nowait(_DISCONNECT)

        service = self._make_service()
        await self._run_capture_to_completion(service, queue)

        self.assertTrue(service._audio_scheduled)

    async def test_no_construction_before_sessioninfo_arrives_even_with_live_jsonl_present(self):
        (self.cache_path / "live.jsonl").write_text(
            json.dumps({"Type": "Heartbeat", "DateTime": "2026-07-18T09:00:00.000Z",
                        "Json": {}}) + "\n")

        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "timing", "topic": "Heartbeat", "data": {}})
        seen_before_sessioninfo = len(_SpyPreProcessor.calls)

        service = self._make_service()

        service._captures["s"] = {
            "status": CaptureStatus.CONNECTING, "cache_path": self.cache_path,
            "message_count": 0, "error": None, "session_type": "race",
        }
        with mock.patch.object(live_capture_module, "F1SignalRClient",
                                lambda cache_path, timeout, is_race=None, scheduled_window=None: _FakeClientWithQueue(queue)), \
             mock.patch.object(live_capture_module, "SessionPreProcessor", _SpyPreProcessor):
            queue.put_nowait(_DISCONNECT)
            await asyncio.wait_for(service._capture_loop("s", self.cache_path), timeout=5.0)

        self.assertEqual(len(_SpyPreProcessor.calls), seen_before_sessioninfo + 1)
        self.assertIsNone(_SpyPreProcessor.calls[-1]["scheduled_start_utc"])


class FallbackPathSessionInfoNeverArrives(_Harness):
    async def test_db_still_built_with_no_schedule_if_sessioninfo_never_arrives(self):
        (self.cache_path / "live.jsonl").write_text(
            json.dumps({"Type": "Heartbeat", "DateTime": "2026-07-18T09:00:00.000Z",
                        "Json": {}}) + "\n")

        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({"type": "timing", "topic": "Heartbeat", "data": {}})
        queue.put_nowait(_DISCONNECT)

        service = self._make_service()
        await self._run_capture_to_completion(service, queue)

        self.assertEqual(len(_SpyPreProcessor.calls), 1)
        call = _SpyPreProcessor.calls[0]
        self.assertEqual(call["session_path"], self.cache_path)
        self.assertIsNone(
            call["scheduled_start_utc"],
            "the fallback construction site passes no scheduled_start_utc at "
            "all (positional call, `SessionPreProcessor(cache_path, \"\")`) "
            "-- must default to None, the documented no-op-gate value",
        )

    async def test_no_db_built_at_all_if_live_jsonl_was_never_written(self):
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait(_DISCONNECT)

        service = self._make_service()
        await self._run_capture_to_completion(service, queue)

        self.assertEqual(len(_SpyPreProcessor.calls), 0)


class SessionTypeThreadedIntoSignalRClientIsRace(_Harness):

    async def test_race_session_type_reaches_client_as_is_race_true(self):
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait(_DISCONNECT)

        service = self._make_service()
        constructed: list = []
        await self._run_capture_to_completion(
            service, queue, session_type="Race", constructed_clients=constructed)

        self.assertEqual(len(constructed), 1)
        self.assertTrue(constructed[0].is_race)

    async def test_practice_session_type_reaches_client_as_is_race_false(self):
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait(_DISCONNECT)

        service = self._make_service()
        constructed: list = []
        await self._run_capture_to_completion(
            service, queue, session_type="Practice 1", constructed_clients=constructed)

        self.assertEqual(len(constructed), 1)
        self.assertFalse(constructed[0].is_race)


if __name__ == "__main__":
    unittest.main()
