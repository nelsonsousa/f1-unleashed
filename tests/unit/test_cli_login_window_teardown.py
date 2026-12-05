import threading
import time
import unittest
from unittest.mock import MagicMock, patch

from app.cli import login


class OnCookieReceivedDoesNotBlock(unittest.TestCase):

    def setUp(self):
        self.handler = login.F1LoginHandler()
        self.handler.window = MagicMock()
        self.handler.save_token = MagicMock()

    def test_returns_without_blocking(self):
        started = time.monotonic()
        self.handler.on_cookie_received('{"data": {"subscriptionToken": "x"}}')
        elapsed = time.monotonic() - started
        self.assertLess(
            elapsed, 0.5,
            "on_cookie_received() must return immediately (window teardown "
            "deferred to a timer), not block the calling thread",
        )

    def test_does_not_destroy_window_synchronously(self):
        self.handler.on_cookie_received('{"data": {"subscriptionToken": "x"}}')
        self.handler.window.destroy.assert_not_called()

    def test_destroys_window_shortly_after_via_separate_thread(self):
        calling_thread = threading.current_thread()
        seen_thread = {}

        def record_and_destroy():
            seen_thread["thread"] = threading.current_thread()

        self.handler.window.destroy.side_effect = record_and_destroy

        self.handler.on_cookie_received('{"data": {"subscriptionToken": "x"}}')
        deadline = time.monotonic() + 3.0
        while not self.handler.window.destroy.called and time.monotonic() < deadline:
            time.sleep(0.05)

        self.handler.window.destroy.assert_called_once()
        self.assertIsNot(
            seen_thread.get("thread"), calling_thread,
            "window.destroy() must run on a different thread than the caller",
        )


class DestroyOrderingAvoidsTheRace(unittest.TestCase):

    def test_evaluate_js_follow_up_precedes_window_close(self):
        handler = login.F1LoginHandler()
        handler.window = MagicMock()
        handler.save_token = MagicMock()

        events = []
        handler.window.destroy.side_effect = lambda: events.append("window_close")

        handler.on_cookie_received('{"data": {"subscriptionToken": "x"}}')
        events.append("evaluate_js_follow_up")

        deadline = time.monotonic() + 3.0
        while "window_close" not in events and time.monotonic() < deadline:
            time.sleep(0.05)

        self.assertEqual(
            events, ["evaluate_js_follow_up", "window_close"],
            "the JS-API call's own evaluate_js() round trip must complete "
            "before the window is torn down, or pywebview's internal "
            "js_bridge_call thread blocks forever waiting on a semaphore "
            "nothing releases",
        )


class MainForcesProcessExit(unittest.TestCase):

    def _run_main_with_result(self, success):
        with patch.object(login.F1LoginHandler, "run", return_value=success), \
             patch.object(login, "_setup_logging"), \
             patch.object(login.logging, "shutdown") as mock_shutdown, \
             patch.object(login.os, "_exit") as mock_exit:
            login.main()
        return mock_shutdown, mock_exit

    def test_success_flushes_logging_then_force_exits_zero(self):
        mock_shutdown, mock_exit = self._run_main_with_result(True)
        mock_shutdown.assert_called_once()
        mock_exit.assert_called_once_with(0)

    def test_failure_flushes_logging_then_force_exits_one(self):
        mock_shutdown, mock_exit = self._run_main_with_result(False)
        mock_shutdown.assert_called_once()
        mock_exit.assert_called_once_with(1)

    def test_logging_is_flushed_before_the_forced_exit(self):
        order = []
        with patch.object(login.F1LoginHandler, "run", return_value=True), \
             patch.object(login, "_setup_logging"), \
             patch.object(login.logging, "shutdown", side_effect=lambda: order.append("shutdown")), \
             patch.object(login.os, "_exit", side_effect=lambda code: order.append("exit")):
            login.main()
        self.assertEqual(order, ["shutdown", "exit"])


if __name__ == "__main__":
    unittest.main()
