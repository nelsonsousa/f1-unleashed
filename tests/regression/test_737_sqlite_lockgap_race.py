"""737 sqlite lockgap race."""
import asyncio
import unittest
from pathlib import Path
from unittest import mock

import app.processing.session as session_module
from app.processing.session import SessionManager


class LiveEngineRegistry:
    def __init__(self):
        self._live: dict[str, set[int]] = {}
        self._peak: dict[str, int] = {}

    def mark_live(self, session_name: str, engine_id: int) -> None:
        s = self._live.setdefault(session_name, set())
        s.add(engine_id)
        self._peak[session_name] = max(self._peak.get(session_name, 0), len(s))

    def mark_stopped(self, session_name: str, engine_id: int) -> None:
        s = self._live.get(session_name)
        if s is not None:
            s.discard(engine_id)

    def current_live_count(self, session_name: str) -> int:
        return len(self._live.get(session_name, ()))

    def peak_live_count(self, session_name: str) -> int:
        return self._peak.get(session_name, 0)


class FakeEngine:
    def __init__(self, session_path, session_name, session_type="", live=False, *,
                 registry: LiveEngineRegistry, label: str = ""):
        self.session_path = session_path
        self.session_name = session_name
        self.session_type = session_type
        self._live = live
        self.client_count = 0
        self._ever_had_client = True
        self._registry = registry
        self.label = label
        self.stop_gate: asyncio.Event = asyncio.Event()
        self.started = False
        self.stopping = False
        self.stopped = False
        self.stop_call_count = 0

    async def start(self) -> None:
        self.started = True
        self._registry.mark_live(self.session_name, id(self))

    async def stop(self) -> None:
        self.stop_call_count += 1
        self.stopping = True
        await self.stop_gate.wait()
        self.stopped = True
        self.stopping = False
        self._registry.mark_stopped(self.session_name, id(self))


SESSION_NAME = "2026_Zandvoort_Race"
SESSION_PATH = Path("/fake/2026_Zandvoort_Race")


def _patch_manager_lookups(manager: SessionManager, registry: LiveEngineRegistry, label: str):
    def _fake_session_engine(session_path, session_name, session_type="", live=False):
        return FakeEngine(session_path, session_name, session_type, live=live,
                           registry=registry, label=label)

    return (
        mock.patch.object(manager, "_find_session_path", return_value=SESSION_PATH),
        mock.patch.object(manager, "_infer_session_type", return_value="race"),
        mock.patch.object(session_module, "SessionEngine", new=_fake_session_engine),
    )


class CleanupEmptyTeardownRacesConcurrentGetOrCreate(unittest.IsolatedAsyncioTestCase):

    async def test_get_or_create_starts_a_second_engine_while_cleanup_empty_teardown_is_still_in_flight(self):
        manager = SessionManager()
        registry = LiveEngineRegistry()

        engine1 = FakeEngine(SESSION_PATH, SESSION_NAME, registry=registry, label="E1")
        await engine1.start()
        engine1.client_count = 0
        engine1._ever_had_client = True
        engine1._live = False
        manager._engines[SESSION_NAME] = engine1

        cleanup_task = asyncio.create_task(manager.cleanup_empty())
        await asyncio.sleep(0)

        self.assertTrue(
            engine1.stopping,
            "setup sanity failed: engine1.stop() should already be in "
            "flight (blocked on its stop_gate) after cleanup_task got "
            "one scheduling turn -- if this fails, the test harness "
            "itself is wrong, not the code under test",
        )
        self.assertNotIn(
            SESSION_NAME, manager._engines,
            "setup sanity failed: remove() should have already popped "
            "engine1 out of the registry SYNCHRONOUSLY, before "
            "awaiting engine1.stop() -- confirming the registry no "
            "longer 'knows about' E1 while its teardown is still "
            "genuinely running",
        )

        patches = _patch_manager_lookups(manager, registry, label="E2")
        with patches[0], patches[1], patches[2]:
            goc_task = asyncio.create_task(manager.get_or_create(SESSION_NAME))
            await asyncio.sleep(0)

            self.assertEqual(
                registry.current_live_count(SESSION_NAME), 1,
                "setup sanity failed: get_or_create() should be blocked "
                "waiting on SessionManager._locks[session_name] -- held by "
                "cleanup_task's in-flight remove() -- and must NOT have "
                "built a second engine yet at this point. If this fails, "
                "either the fix isn't serializing get_or_create() against "
                "remove(), or the harness is broken.",
            )

            engine1.stop_gate.set()
            await asyncio.wait_for(cleanup_task, timeout=5)
            engine2 = await asyncio.wait_for(goc_task, timeout=5)

        self.assertTrue(engine1.stopped)
        self.assertIsNot(
            engine2, engine1,
            "get_or_create() must have built a genuinely new engine after "
            "waiting for the lock, not returned the stale, now-removed "
            "engine1",
        )

        peak = registry.peak_live_count(SESSION_NAME)
        self.assertEqual(
            peak, 1,
            f"BUG: {peak} engines were simultaneously 'live' "
            f"for '{SESSION_NAME}' at some point during this interleaving. "
            f"remove()/cleanup_empty() must serialize against "
            f"SessionManager._locks[session_name], the exact lock "
            f"get_or_create() itself relies on, so get_or_create() cannot "
            f"build engine2 while engine1's cleanup_empty()-triggered "
            f"teardown is still in flight. This is the "
            f"unsynchronized-teardown-vs-create race, Path A.",
        )
        self.assertEqual(registry.current_live_count(SESSION_NAME), 1)


class GetOrCreateDiscardRacesIndependentCleanupEmpty(unittest.IsolatedAsyncioTestCase):

    async def test_independent_cleanup_empty_double_stops_the_engine_get_or_create_is_already_discarding(self):
        manager = SessionManager()
        registry = LiveEngineRegistry()

        engine1 = FakeEngine(SESSION_PATH, SESSION_NAME, registry=registry, label="E1")
        await engine1.start()
        engine1.client_count = 0
        engine1._ever_had_client = True
        engine1._live = False
        manager._engines[SESSION_NAME] = engine1

        patches = _patch_manager_lookups(manager, registry, label="E2")
        with patches[0], patches[1], patches[2]:
            goc_task = asyncio.create_task(manager.get_or_create(SESSION_NAME))
            await asyncio.sleep(0)

            try:
                self.assertTrue(
                    engine1.stopping,
                    "setup sanity failed: get_or_create()'s own discard "
                    "should already be blocked inside engine1.stop()",
                )
                self.assertIn(
                    SESSION_NAME, manager._engines,
                    "setup sanity failed: get_or_create() has not yet "
                    "reached its `del self._engines[session_name]` -- "
                    "engine1 should still be registered while its discard "
                    "is in flight",
                )
                self.assertEqual(engine1.stop_call_count, 1)

                cleanup_task = asyncio.create_task(manager.cleanup_empty())
                await asyncio.sleep(0)

                self.assertEqual(
                    engine1.stop_call_count, 1,
                    f"BUG: engine1.stop() was invoked "
                    f"{engine1.stop_call_count} time(s), not the expected "
                    f"1. An independent cleanup_empty() call was able to see "
                    f"engine1 still registered with client_count==0 -- "
                    f"since cleanup_empty()/remove() never acquire "
                    f"SessionManager._locks[session_name] -- and invoke "
                    f"engine1.stop() a SECOND, unsynchronized time while "
                    f"get_or_create()'s own discard-and-rebuild for the "
                    f"SAME engine was still mid-flight, itself holding "
                    f"that very lock. Two concurrent stop() invocations on "
                    f"one engine are not designed to run concurrently.",
                )
            finally:
                engine1.stop_gate.set()
                await asyncio.gather(goc_task, cleanup_task, return_exceptions=True)


class ConcurrentRemoveCallsForSameSessionRaceEachOtherHarmlessly(unittest.IsolatedAsyncioTestCase):

    async def test_second_concurrent_remove_call_finds_entry_already_gone_and_returns_cleanly(self):
        manager = SessionManager()
        registry = LiveEngineRegistry()

        engine1 = FakeEngine(SESSION_PATH, SESSION_NAME, registry=registry, label="E1")
        await engine1.start()
        engine1.client_count = 0
        engine1._ever_had_client = True
        engine1._live = False
        manager._engines[SESSION_NAME] = engine1

        remove_task_1 = asyncio.create_task(manager.remove(SESSION_NAME))
        await asyncio.sleep(0)

        self.assertTrue(
            engine1.stopping,
            "setup sanity failed: the first remove() call should already "
            "be blocked inside engine1.stop(), holding the per-session lock",
        )
        self.assertNotIn(
            SESSION_NAME, manager._engines,
            "setup sanity failed: the first remove() call should have "
            "already popped engine1 out of the registry SYNCHRONOUSLY, "
            "before awaiting its stop()",
        )

        remove_task_2 = asyncio.create_task(manager.remove(SESSION_NAME))
        await asyncio.sleep(0)

        self.assertEqual(
            engine1.stop_call_count, 1,
            "the second remove() call must not have invoked stop() a "
            "second time before the first call's lock is released -- it "
            "should be blocked waiting on the lock, not racing past it",
        )

        engine1.stop_gate.set()
        await asyncio.wait_for(remove_task_1, timeout=5)

        await asyncio.wait_for(remove_task_2, timeout=5)

        self.assertEqual(
            engine1.stop_call_count, 1,
            "the second, independent remove() call for the same session "
            "must NOT invoke stop() a second time -- it should find the "
            "registry entry already gone (popped by the first call) and "
            "return cleanly via the `if current is None: return` guard",
        )
        self.assertNotIn(SESSION_NAME, manager._engines)
        self.assertTrue(engine1.stopped)


if __name__ == "__main__":
    unittest.main()
