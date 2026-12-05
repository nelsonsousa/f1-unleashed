import asyncio
import logging
import unittest
from unittest import mock

from app.services.live_capture import _log_task_exception

_LOGGER_NAME = "app.services.live_capture"


class LogTaskExceptionTest(unittest.TestCase):
    def test_failed_task_is_logged(self):
        async def _run():
            async def boom():
                raise ValueError("kaboom")

            t = asyncio.create_task(boom())
            t.add_done_callback(_log_task_exception)
            with self.assertRaises(ValueError):
                await t
            await asyncio.sleep(0)

        with self.assertLogs(_LOGGER_NAME, level="ERROR") as cm:
            asyncio.run(_run())
        self.assertTrue(
            any("background task failed" in line for line in cm.output),
            cm.output,
        )

    def test_cancelled_task_is_not_logged(self):
        logger = logging.getLogger(_LOGGER_NAME)

        async def _run():
            async def sleeper():
                await asyncio.sleep(30)

            t = asyncio.create_task(sleeper())
            t.add_done_callback(_log_task_exception)
            await asyncio.sleep(0)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
            await asyncio.sleep(0)

        with mock.patch.object(logger, "error") as m_error:
            asyncio.run(_run())
        m_error.assert_not_called()

    def test_successful_task_is_not_logged(self):
        logger = logging.getLogger(_LOGGER_NAME)

        async def _run():
            async def ok():
                return 42

            t = asyncio.create_task(ok())
            t.add_done_callback(_log_task_exception)
            await t
            await asyncio.sleep(0)

        with mock.patch.object(logger, "error") as m_error:
            asyncio.run(_run())
        m_error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
