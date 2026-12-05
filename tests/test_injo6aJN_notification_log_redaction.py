import unittest
from unittest import mock

import requests

from app import notifications

URL = "https://ntfy.sh/secret-topic-name"


class FailureLogDoesNotEchoWebhook(unittest.TestCase):
    def _send_failing(self, exc):
        with mock.patch("app.settings.get", return_value=URL), \
             mock.patch("requests.post", side_effect=exc), \
             self.assertLogs(notifications.logger, "ERROR") as logs:
            result = notifications.send_notification("t", "m")
        return result, "\n".join(r.getMessage() for r in logs.records)

    def test_exception_text_with_the_webhook_url_is_not_logged(self):
        result, text = self._send_failing(
            requests.ConnectionError("HTTPSConnectionPool: " + URL + " refused"))
        self.assertFalse(result)
        self.assertNotIn("secret-topic-name", text)
        self.assertNotIn(URL, text)

    def test_failure_log_names_the_exception_type(self):
        _, text = self._send_failing(requests.exceptions.MissingSchema("Invalid URL " + URL))
        self.assertIn("MissingSchema", text)
        self.assertIn("Failed to send notification", text)
