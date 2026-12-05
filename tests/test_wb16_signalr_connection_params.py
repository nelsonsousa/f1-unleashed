import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import settings as settings_store
import app.services.signalr_client as signalr_mod
from app.services.signalr_client import F1SignalRClient

_OLD_CONNECTION_URL = "wss://livetiming.formula1.com/signalrcore"
_OLD_NEGOTIATE_URL = "https://livetiming.formula1.com/signalrcore/negotiate"
_OLD_TIMEOUT = 120
_OLD_RECONNECT_BASE = 5.0
_OLD_RECONNECT_MAX = 60.0
_OLD_MAX_RECONNECT_ATTEMPTS = 0


def _reset_settings_cache():
    """Reset settings cache."""
    settings_store._cache = None


class UrlParityWithOldHardcodedConstants(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_connection_url_matches_old_constant(self):
        self.assertEqual(signalr_mod._signalr_connection_url(), _OLD_CONNECTION_URL)

    def test_negotiate_url_matches_old_constant(self):
        self.assertEqual(signalr_mod._signalr_negotiate_url(), _OLD_NEGOTIATE_URL)

    def test_connection_url_uses_wss_scheme(self):
        self.assertTrue(signalr_mod._signalr_connection_url().startswith("wss://"))

    def test_negotiate_url_uses_https_scheme(self):
        self.assertTrue(signalr_mod._signalr_negotiate_url().startswith("https://"))

    def test_no_hardcoded_url_module_constants_remain(self):
        import inspect
        src = inspect.getsource(signalr_mod)
        self.assertNotIn('SIGNALR_CONNECTION_URL = "wss://livetiming.formula1.com', src)
        self.assertNotIn('SIGNALR_NEGOTIATE_URL = "https://livetiming.formula1.com', src)


class UrlsShareTheEstablishedBaseHostSetting(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)

    def test_both_urls_start_with_the_shared_base_host(self):
        base = settings_store.get("endpoints.f1LivetimingBase")
        ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
        self.assertTrue(signalr_mod._signalr_connection_url().startswith(ws_base))
        self.assertTrue(signalr_mod._signalr_negotiate_url().startswith(base))


class ReconnectAndTimeoutDefaultsMatchOldHardcodedConstants(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _client(self, **kwargs):
        return F1SignalRClient(cache_path=Path(self.tmp.name), **kwargs)

    def test_default_timeout_matches_old_constant(self):
        self.assertEqual(self._client()._timeout, _OLD_TIMEOUT)

    def test_default_reconnect_base_matches_old_constant(self):
        self.assertEqual(self._client()._reconnect_base, _OLD_RECONNECT_BASE)

    def test_default_reconnect_max_matches_old_constant(self):
        self.assertEqual(self._client()._reconnect_max, _OLD_RECONNECT_MAX)

    def test_default_max_reconnect_attempts_matches_old_constant(self):
        self.assertEqual(
            self._client()._max_reconnect_attempts, _OLD_MAX_RECONNECT_ATTEMPTS
        )

    def test_settings_defaults_json_values_match_old_constants(self):
        self.assertEqual(settings_store.get("signalr.timeoutSeconds"), _OLD_TIMEOUT)
        self.assertEqual(
            settings_store.get("signalr.reconnectBaseSeconds"), _OLD_RECONNECT_BASE
        )
        self.assertEqual(
            settings_store.get("signalr.reconnectMaxSeconds"), _OLD_RECONNECT_MAX
        )
        self.assertEqual(
            settings_store.get("signalr.maxReconnectAttempts"),
            _OLD_MAX_RECONNECT_ATTEMPTS,
        )


class ExplicitCallerOverridesStillWin(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_explicit_timeout_zero_is_not_overridden_by_settings_default(self):
        client = F1SignalRClient(cache_path=Path(self.tmp.name), timeout=0)
        self.assertEqual(client._timeout, 0)

    def test_explicit_reconnect_values_are_used_verbatim(self):
        client = F1SignalRClient(
            cache_path=Path(self.tmp.name),
            reconnect_base=1.0,
            reconnect_max=2.0,
            max_reconnect_attempts=3,
        )
        self.assertEqual(client._reconnect_base, 1.0)
        self.assertEqual(client._reconnect_max, 2.0)
        self.assertEqual(client._max_reconnect_attempts, 3)


class LiveCaptureConstructionUsesSettingsBackedDefaultsForOmittedParams(
    unittest.TestCase
):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_live_capture_call_shape_resolves_omitted_defaults(self):
        client = F1SignalRClient(cache_path=Path(self.tmp.name), timeout=0)
        self.assertEqual(client._timeout, 0)
        self.assertEqual(client._reconnect_base, _OLD_RECONNECT_BASE)
        self.assertEqual(client._reconnect_max, _OLD_RECONNECT_MAX)
        self.assertEqual(
            client._max_reconnect_attempts, _OLD_MAX_RECONNECT_ATTEMPTS
        )


class SettingsOverridePropagatesToBothDerivedUrls(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.sfile = self.home / "settings.json"
        self._patches = (
            mock.patch.object(settings_store, "SETTINGS_FILE", self.sfile),
            mock.patch.object(settings_store, "DATA_HOME", self.home),
            mock.patch.object(settings_store, "_cache", None),
        )
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)

    def test_overriding_base_host_changes_both_derived_urls(self):
        self.sfile.write_text(json.dumps({
            "endpoints": {"f1LivetimingBase": "https://mirror.test.invalid"}
        }))
        self.assertEqual(
            signalr_mod._signalr_connection_url(),
            "wss://mirror.test.invalid/signalrcore",
        )
        self.assertEqual(
            signalr_mod._signalr_negotiate_url(),
            "https://mirror.test.invalid/signalrcore/negotiate",
        )

    def test_overriding_connection_path_changes_only_connection_url(self):
        self.sfile.write_text(json.dumps({
            "signalr": {"connectionPath": "/mirror-core"}
        }))
        self.assertEqual(
            signalr_mod._signalr_connection_url(),
            "wss://livetiming.formula1.com/mirror-core",
        )
        self.assertEqual(
            signalr_mod._signalr_negotiate_url(), _OLD_NEGOTIATE_URL
        )

    def test_overriding_one_signalr_tuning_value_leaves_siblings_at_default(self):
        self.sfile.write_text(json.dumps({
            "signalr": {"maxReconnectAttempts": 5}
        }))
        self.assertEqual(settings_store.get("signalr.maxReconnectAttempts"), 5)
        self.assertEqual(
            settings_store.get("signalr.timeoutSeconds"), _OLD_TIMEOUT
        )
        self.assertEqual(
            settings_store.get("signalr.reconnectBaseSeconds"), _OLD_RECONNECT_BASE
        )

    def test_overridden_max_reconnect_attempts_reaches_the_client_instance(self):
        self.sfile.write_text(json.dumps({
            "signalr": {"maxReconnectAttempts": 7}
        }))
        client = F1SignalRClient(cache_path=self.home / "cache")
        self.assertEqual(client._max_reconnect_attempts, 7)


class ConnectAndServeUsesSettingsBackedUrls(unittest.TestCase):

    def setUp(self):
        _reset_settings_cache()
        self.addCleanup(_reset_settings_cache)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_pre_negotiate_requests_the_settings_backed_negotiate_url(self):
        client = F1SignalRClient(cache_path=Path(self.tmp.name))
        client._is_running = False

        fake_response = mock.Mock()
        fake_response.cookies = {}

        fake_connection = mock.Mock()
        fake_builder = mock.Mock()
        fake_builder.with_url.return_value = fake_builder
        fake_builder.configure_logging.return_value = fake_builder
        fake_builder.build.return_value = fake_connection

        with mock.patch.object(
            signalr_mod, "requests"
        ) as fake_requests, mock.patch.object(
            signalr_mod, "HubConnectionBuilder", return_value=fake_builder
        ):
            fake_requests.options.return_value = fake_response
            outcome = client._connect_and_serve()

        self.assertEqual(outcome, "error")
        fake_requests.options.assert_called_once()
        called_url = fake_requests.options.call_args[0][0]
        self.assertEqual(called_url, _OLD_NEGOTIATE_URL)
        fake_builder.with_url.assert_called_once()
        called_ws_url = fake_builder.with_url.call_args[0][0]
        self.assertEqual(called_ws_url, _OLD_CONNECTION_URL)


class OutOfScopeCodeUntouched(unittest.TestCase):

    def test_feed_and_subscribe_method_names_still_hardcoded(self):
        import inspect
        src = inspect.getsource(signalr_mod)
        self.assertIn('.on("feed", self._on_feed)', src)
        self.assertIn('"Subscribe",', src)

    def test_awsalbcors_cookie_handling_still_present(self):
        import inspect
        src = inspect.getsource(signalr_mod)
        self.assertIn("AWSALBCORS", src)


if __name__ == "__main__":
    unittest.main()
