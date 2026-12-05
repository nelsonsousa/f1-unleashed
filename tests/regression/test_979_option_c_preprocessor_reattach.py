import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import live_capture as live_capture_module
from app.services.live_capture import CaptureStatus, LiveCaptureService
from tests.integration.test_live_capture_preprocessor_deferral import (
    _DISCONNECT,
    _FakeClientWithQueue,
    _session_info_message,
)

GRACE_S = 1.5
_ORIGINAL_GRACE = getattr(LiveCaptureService, "_preprocessor_grace_s", None)


class _Spy:
    instances: list = []
    events: list = []

    def __init__(self, session_path, session_type, *, scheduled_start_utc=None):
        self.session_path = session_path
        self.failed = False
        self.stream_lag_s = 7.0
        self.run_calls = 0
        self.stop_calls = 0
        self.close_calls = 0
        self._stop_event = asyncio.Event()
        type(self).instances.append(self)

    async def run(self, tail_follow=False, on_caught_up=None, **kwargs):
        self.run_calls += 1
        await self._stop_event.wait()

    async def stop(self):
        self.stop_calls += 1
        type(self).events.append("stop")
        self._stop_event.set()

    def close(self):
        self.close_calls += 1
        type(self).events.append("close")


async def _until(predicate, timeout=5.0):
    deadline = asyncio.get_event_loop().time() + timeout
    while not predicate():
        if asyncio.get_event_loop().time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.01)


class _Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        _Spy.instances = []
        _Spy.events = []
        self.root = Path(tempfile.mkdtemp())
        self.cache_path = self.root / "2026" / "01_Test_GP" / "9999_Race"
        self.cache_path.mkdir(parents=True)
        (self.cache_path / "live.jsonl").write_text(
            json.dumps({"Type": "SessionInfo", "DateTime": "2026-07-18T09:00:00.000Z",
                        "Json": {}}) + "\n")
        self.service = LiveCaptureService(cache_dir=str(self.root))
        self.service._start_audio = lambda *a, **k: None
        patches = [
            mock.patch.object(live_capture_module, "SessionPreProcessor", _Spy),
            mock.patch.object(LiveCaptureService, "_preprocessor_grace_s",
                              lambda self: GRACE_S, create=True),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addAsyncCleanup(self._drain)

    async def _drain(self):
        for entry in list(getattr(self.service, "_lingering", {}).values()):
            await self.service._finalise_lingering(entry)

    def _queue(self, *messages):
        queue: asyncio.Queue = asyncio.Queue()
        for m in messages:
            queue.put_nowait(m)
        return queue

    def _start(self, sid, queue, session_type="race"):
        self.service._captures[sid] = {
            "status": CaptureStatus.CONNECTING, "cache_path": self.cache_path,
            "message_count": 0, "error": None, "session_type": session_type,
        }
        patch = mock.patch.object(
            live_capture_module, "F1SignalRClient",
            lambda cache_path, timeout, is_race=None, scheduled_window=None: _FakeClientWithQueue(queue))
        patch.start()
        self.addCleanup(patch.stop)
        return asyncio.create_task(self.service._capture_loop(sid, self.cache_path))

    async def _run(self, sid, *messages, session_type="race"):
        task = self._start(sid, self._queue(*messages), session_type)
        await asyncio.wait_for(task, timeout=5.0)

    def _info(self):
        return _session_info_message("2026-07-18T10:00:00", "+01:00:00")


class ReattachOnCaptureStart(_Base):
    async def test_ac_c1_second_capture_reattaches_without_new_preprocessor_or_rerun(self):
        await self._run("a", self._info(), _DISCONNECT)
        first = _Spy.instances[0]
        task = self._start("b", self._queue(self._info()))
        await _until(lambda: self.service._active_preprocessor is first)
        self.assertEqual(len(_Spy.instances), 1)
        self.assertEqual(first.run_calls, 1)
        self.assertEqual(first.stop_calls, 0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_ac_c1_generation_not_bumped_on_reattach(self):
        await self._run("a", self._info(), _DISCONNECT)
        before = self.service.caught_up_generation(self.cache_path)
        task = self._start("b", self._queue(self._info()))
        await _until(lambda: self.service._active_preprocessor is not None)
        self.assertEqual(self.service.caught_up_generation(self.cache_path), before)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_ac_c1_reattach_works_when_second_capture_never_sees_session_info(self):
        await self._run("a", self._info(), _DISCONNECT)
        await self._run("b", _DISCONNECT)
        self.assertEqual(len(_Spy.instances), 1)
        self.assertEqual(_Spy.instances[0].run_calls, 1)

    async def test_ac_c8_reattach_does_not_mark_replaying(self):
        await self._run("a", self._info(), _DISCONNECT)
        self.service._caught_up_callback(self.cache_path)()
        task = self._start("b", self._queue(self._info()))
        await _until(lambda: self.service._active_preprocessor is not None)
        self.assertTrue(self.service.is_caught_up(self.cache_path))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task


class GraceInsteadOfImmediateStop(_Base):
    async def test_ac_c2_stop_without_ends_lingers_and_does_not_finalise(self):
        await self._run("a", self._info(), _DISCONNECT)
        pre = _Spy.instances[0]
        self.assertEqual(pre.stop_calls, 0)
        self.assertEqual(pre.close_calls, 0)
        self.assertEqual(len(getattr(self.service, "_lingering", {})), 1)

    async def test_ac_c2_default_grace_is_twenty_minutes(self):
        service = LiveCaptureService(cache_dir=str(self.root))
        self.assertEqual(_ORIGINAL_GRACE(service), 20 * 60)

    async def test_ac_c3_grace_expiry_finalises_exactly_once(self):
        await self._run("a", self._info(), _DISCONNECT)
        pre = _Spy.instances[0]
        await asyncio.sleep(GRACE_S + 0.3)
        self.assertEqual(pre.stop_calls, 1)
        self.assertEqual(pre.close_calls, 1)
        self.assertEqual(getattr(self.service, "_lingering", {}), {})
        await asyncio.sleep(GRACE_S + 0.3)
        self.assertEqual(pre.stop_calls, 1)
        self.assertEqual(pre.close_calls, 1)

    async def test_ac_c3_session_ends_finalises_immediately_once(self):
        ends = {"type": "timing", "topic": "SessionStatus", "data": {"Status": "Ends"}}
        with mock.patch.object(live_capture_module, "run_end_of_session_analysis",
                               mock.AsyncMock()):
            await self._run("a", self._info(), ends, _DISCONNECT)
        pre = _Spy.instances[0]
        self.assertEqual(pre.stop_calls, 1)
        self.assertEqual(pre.close_calls, 1)
        self.assertEqual(getattr(self.service, "_lingering", {}), {})
        await asyncio.sleep(GRACE_S + 0.2)
        self.assertEqual(pre.stop_calls, 1)

    async def test_ac_c3_reattach_then_ends_finalises_once_and_not_on_reattach(self):
        await self._run("a", self._info(), _DISCONNECT)
        pre = _Spy.instances[0]
        ends = {"type": "timing", "topic": "SessionStatus", "data": {"Status": "Ends"}}
        with mock.patch.object(live_capture_module, "run_end_of_session_analysis",
                               mock.AsyncMock()):
            await self._run("b", self._info(), ends, _DISCONNECT)
        await asyncio.sleep(GRACE_S + 0.3)
        self.assertEqual(len(_Spy.instances), 1)
        self.assertEqual(pre.stop_calls, 1)
        self.assertEqual(pre.close_calls, 1)

    async def test_ac_c4_reattach_cancels_the_grace_timer(self):
        await self._run("a", self._info(), _DISCONNECT)
        pre = _Spy.instances[0]
        task = self._start("b", self._queue(self._info()))
        await asyncio.sleep(GRACE_S * 2)
        self.assertEqual(pre.stop_calls, 0)
        self.assertEqual(getattr(self.service, "_lingering", {}), {})
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_ac_c4_second_stop_starts_a_fresh_grace(self):
        await self._run("a", self._info(), _DISCONNECT)
        pre = _Spy.instances[0]
        await self._run("b", self._info(), _DISCONNECT)
        self.assertEqual(pre.stop_calls, 0)
        await asyncio.sleep(GRACE_S + 0.3)
        self.assertEqual(pre.stop_calls, 1)
        self.assertEqual(pre.close_calls, 1)

    async def test_cancelled_capture_also_lingers(self):
        task = self._start("a", self._queue(self._info()))
        await _until(lambda: self.service._active_preprocessor is not None)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        pre = _Spy.instances[0]
        self.assertEqual(pre.stop_calls, 0)
        self.assertEqual(len(getattr(self.service, "_lingering", {})), 1)


class CleanupWaitsForFinalisation(_Base):
    async def test_ac_c5_keep_files_off_removes_only_after_finalisation(self):
        real_get = live_capture_module.settings.get

        def _get(key, default=None):
            if key.startswith("keepFiles."):
                return False
            return real_get(key, default)

        with mock.patch.object(live_capture_module.settings, "get", _get):
            await self._run("a", self._info(), _DISCONNECT)
            self.assertTrue(self.cache_path.exists())
            self.assertEqual(_Spy.events, [])
            await asyncio.sleep(GRACE_S + 1.0)
        self.assertEqual(_Spy.events, ["stop", "close"])
        self.assertFalse(self.cache_path.exists())

    async def test_ac_c5_reattach_means_no_removal_at_first_capture_end(self):
        real_get = live_capture_module.settings.get

        def _get(key, default=None):
            if key.startswith("keepFiles."):
                return False
            return real_get(key, default)

        with mock.patch.object(live_capture_module.settings, "get", _get):
            await self._run("a", self._info(), _DISCONNECT)
            task = self._start("b", self._queue(self._info()))
            await asyncio.sleep(GRACE_S * 2)
            self.assertTrue(self.cache_path.exists())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task


class FinaliseRobustness(_Base):
    async def test_preprocessor_task_error_at_finalisation_still_closes(self):
        ends = {"type": "timing", "topic": "SessionStatus", "data": {"Status": "Ends"}}

        async def _boom(self, tail_follow=False, on_caught_up=None, **kwargs):
            await self._stop_event.wait()
            raise RuntimeError("boom")

        with mock.patch.object(_Spy, "run", _boom), \
                mock.patch.object(live_capture_module, "run_end_of_session_analysis",
                                  mock.AsyncMock()):
            await self._run("a", self._info(), ends, _DISCONNECT)
        self.assertEqual(_Spy.instances[0].close_calls, 1)

    async def test_cleanup_oserror_is_swallowed(self):
        real_get = live_capture_module.settings.get

        def _get(key, default=None):
            if key.startswith("keepFiles."):
                return False
            return real_get(key, default)

        ends = {"type": "timing", "topic": "SessionStatus", "data": {"Status": "Ends"}}
        with mock.patch.object(live_capture_module.settings, "get", _get), \
                mock.patch("shutil.rmtree", side_effect=OSError("denied")), \
                mock.patch.object(live_capture_module, "run_end_of_session_analysis",
                                  mock.AsyncMock()):
            await self._run("a", self._info(), ends, _DISCONNECT)
        self.assertTrue(self.cache_path.exists())


class OnePreprocessorPerPath(_Base):
    async def test_ac_c6_active_preprocessor_cleared_while_lingering_and_restored_on_reattach(self):
        await self._run("a", self._info(), _DISCONNECT)
        self.assertIsNone(self.service._active_preprocessor)
        self.assertEqual(self.service._current_stream_lag_s(), 0.0)
        task = self._start("b", self._queue(self._info()))
        await _until(lambda: self.service._active_preprocessor is not None)
        self.assertIs(self.service._active_preprocessor, _Spy.instances[0])
        self.assertEqual(self.service._current_stream_lag_s(), 7.0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_ac_c6_different_path_gets_its_own_preprocessor(self):
        await self._run("a", self._info(), _DISCONNECT)
        other = self.root / "2026" / "01_Test_GP" / "9998_Sprint"
        other.mkdir(parents=True)
        (other / "live.jsonl").write_text("{}\n")
        self.service._captures["b"] = {
            "status": CaptureStatus.CONNECTING, "cache_path": other,
            "message_count": 0, "error": None, "session_type": "race"}
        queue = self._queue(self._info(), _DISCONNECT)
        with mock.patch.object(
                live_capture_module, "F1SignalRClient",
                lambda cache_path, timeout, is_race=None, scheduled_window=None: _FakeClientWithQueue(queue)):
            await asyncio.wait_for(self.service._capture_loop("b", other), timeout=5.0)
        self.assertEqual(len(_Spy.instances), 2)
        self.assertEqual(len(getattr(self.service, "_lingering", {})), 2)

    async def test_ac_c6_failed_lingering_preprocessor_is_not_reattached(self):
        await self._run("a", self._info(), _DISCONNECT)
        first = _Spy.instances[0]
        first.failed = True
        task = self._start("b", self._queue(self._info()))
        await _until(lambda: len(_Spy.instances) == 2)
        self.assertEqual(first.stop_calls, 1)
        self.assertEqual(first.close_calls, 1)
        self.assertIs(self.service._active_preprocessor, _Spy.instances[1])
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_ac_c6_finished_lingering_task_is_not_reattached(self):
        await self._run("a", self._info(), _DISCONNECT)
        first = _Spy.instances[0]
        first._stop_event.set()
        await _until(lambda: self.service._lingering[self.cache_path.resolve()]["task"].done())
        task = self._start("b", self._queue(self._info()))
        await _until(lambda: len(_Spy.instances) == 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task


class FirstStartUnchanged(_Base):
    async def test_ac_c7_first_start_creates_and_runs_one_preprocessor_and_marks_replaying(self):
        task = self._start("a", self._queue(self._info()))
        await _until(lambda: _Spy.instances and _Spy.instances[0].run_calls == 1)
        self.assertEqual(len(_Spy.instances), 1)
        self.assertFalse(self.service.is_caught_up(self.cache_path))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_ac_c7_no_live_jsonl_no_preprocessor_no_linger(self):
        (self.cache_path / "live.jsonl").unlink()
        await self._run("a", _DISCONNECT)
        self.assertEqual(_Spy.instances, [])
        self.assertEqual(getattr(self.service, "_lingering", {}), {})


if __name__ == "__main__":
    unittest.main()
