"""917 save messages blocks event loop."""
import asyncio
import threading
import unittest
from pathlib import Path
from unittest import mock

from app.processing.preprocessor import SessionPreProcessor

HEARTBEAT_INTERVAL_S = 0.01
HEARTBEAT_TICKS_REQUIRED = 5
SAFETY_TIMEOUT_S = 2.0


def _build_preprocessor() -> SessionPreProcessor:
    pp = SessionPreProcessor(Path("/nonexistent/917-red-gate-session"), "race")
    pp._output_buffer = [(0, "trackStatus", '{"status": "green"}')]
    return pp


async def _run_scenario(pp: SessionPreProcessor):
    save_started = threading.Event()
    release = threading.Event()
    outcome = {"released_by_heartbeat": None, "ticks": 0}
    stop = asyncio.Event()

    async def heartbeat():
        while not stop.is_set():
            if save_started.is_set():
                outcome["ticks"] += 1
                if outcome["ticks"] >= HEARTBEAT_TICKS_REQUIRED:
                    release.set()
            await asyncio.sleep(HEARTBEAT_INTERVAL_S)

    def blocking_save_messages(_messages):
        save_started.set()
        outcome["released_by_heartbeat"] = release.wait(SAFETY_TIMEOUT_S)

    hb_task = asyncio.create_task(heartbeat())
    try:
        with mock.patch.object(pp._db, "save_messages", side_effect=blocking_save_messages):
            await pp._flush_buffer()
    finally:
        stop.set()
        await hb_task

    return outcome


class SaveMessagesBlocksEventLoop(unittest.TestCase):

    def test_flush_buffer_does_not_starve_concurrent_heartbeat_task(self):
        pp = _build_preprocessor()

        outcome = asyncio.run(_run_scenario(pp))

        self.assertTrue(
            outcome["released_by_heartbeat"],
            f"save_messages was still in flight and the heartbeat coroutine (yields every "
            f"{HEARTBEAT_INTERVAL_S}s) reached only {outcome['ticks']}/{HEARTBEAT_TICKS_REQUIRED} "
            f"ticks within {SAFETY_TIMEOUT_S}s -- SessionPreProcessor._flush_buffer() calls "
            f"save_messages synchronously with no await/asyncio.to_thread, so a slow commit "
            f"blocks the entire shared event loop for its full duration, starving every other "
            f"task on it (including SessionEngine._playback_loop's state:clock heartbeat) -- "
            f"this is the mechanism behind Trello card #917 (client freezes, a seek unsticks it)")
        self.assertGreaterEqual(outcome["ticks"], HEARTBEAT_TICKS_REQUIRED)


if __name__ == "__main__":
    unittest.main()
