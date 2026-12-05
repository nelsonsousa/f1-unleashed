import unittest
from unittest import mock

from app import notifications


def _post_url(stored):
    with mock.patch("app.settings.get", return_value=stored), \
         mock.patch("requests.post") as post:
        result = notifications.send_notification("t", "m")
    return result, post


class WebhookSchemeNormalisedAtSend(unittest.TestCase):
    def test_schemeless_value_posts_to_https(self):
        result, post = _post_url("ntfy.sh/my-topic")
        self.assertTrue(result)
        self.assertEqual(post.call_args.args[0], "https://ntfy.sh/my-topic")

    def test_explicit_http_is_kept(self):
        _, post = _post_url("http://ntfy.local/my-topic")
        self.assertEqual(post.call_args.args[0], "http://ntfy.local/my-topic")

    def test_explicit_https_is_kept(self):
        _, post = _post_url("https://ntfy.sh/my-topic")
        self.assertEqual(post.call_args.args[0], "https://ntfy.sh/my-topic")

    def test_surrounding_whitespace_is_stripped(self):
        _, post = _post_url("  ntfy.sh/my-topic \n")
        self.assertEqual(post.call_args.args[0], "https://ntfy.sh/my-topic")

    def test_empty_value_sends_nothing(self):
        for stored in ("", "   ", None):
            result, post = _post_url(stored)
            self.assertFalse(result)
            post.assert_not_called()
