import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import settings as settings_store

_REPO_ROOT = Path(__file__).resolve().parent.parent

_EXPECTED_OLD_DEFAULTS = {
    "debug": False,
    "telemetry": False,
    "cacheDir": "",
    "audio": {"practice": True, "qualifying": True, "race": True},
    "teamRadio": {"practice": True, "qualifying": True, "race": True},
    "keepFiles": {"practice": True, "qualifying": True, "race": True},
    "teamRadioAutoplay": False,
    "ntfy": {
        "webhookUrl": "",
        "sessionLive": True,
        "preSession": True,
        "preSessionLeadMinutes": 60,
        "tokenExpiry": True,
        "repeat": False,
        "newTopicDetected": True,
    },
    "alerts": {
        "favouriteDrivers": [],
        "favouriteTeams": [],
    },
    "auth": {
        "expiryWarningHours": 24.0,
        "expiryCheckIntervalSeconds": 3600,
    },
    "scheduler": {
        "scheduleRefreshIntervalSeconds": 3600,
        "scheduleSelfHealIntervalSeconds": 3600,
        "serverReadyGraceSeconds": 5,
        "loginMilestonesHours": [24, 12, 6, 3, 2, 1],
        "pollDefaultSeconds": 3600,
        "pollNearSeconds": 300,
        "pollImminentSeconds": 60,
        "pollErrorRecoverySeconds": 60,
    },
    "endpoints": {
        "f1LivetimingBase": "https://livetiming.formula1.com",
        "f1LivetimingStaticPath": "/static",
        "f1LivetimingSessionInfoPath": "/SessionInfo.json",
    },
    "livetimingFetch": {
        "userAgent": "F1-Timing-App/1.0",
        "requestTimeoutSeconds": 60,
        "downloadConcurrency": 5,
        "completenessTailBytes": 65536,
        "sessionInfoCacheTtlSeconds": 60,
        "audioChunkBytes": 16384,
        "audioIdleTimeoutSeconds": 60.0,
    },
    "signalr": {
        "connectionPath": "/signalrcore",
        "negotiatePath": "/signalrcore/negotiate",
        "timeoutSeconds": 120,
        "reconnectBaseSeconds": 5.0,
        "reconnectMaxSeconds": 60.0,
        "maxReconnectAttempts": 0,
    },
    "teamColors": {
        "byCarNumber": {
            "1": "#ff8000", "81": "#ff8000",
            "3": "#1e3d7b", "6": "#1e3d7b",
            "16": "#e8002d", "44": "#e8002d",
            "12": "#00d4be", "63": "#00d4be",
            "14": "#1a7a5a", "18": "#1a7a5a",
            "10": "#00a1e8", "43": "#00a1e8",
            "23": "#0f4c91", "55": "#0f4c91",
            "30": "#2d826d", "41": "#2d826d",
            "31": "#ffffff", "87": "#ffffff",
            "5": "#990000", "27": "#990000",
            "11": "#6e6e70", "77": "#6e6e70",
        },
        "default": "#888888",
    },
    "weather": {
        "cacheTtlHours": 6,
        "forecastUrl": "https://api.open-meteo.com/v1/forecast",
        "archiveUrl": "https://archive-api.open-meteo.com/v1/archive",
        "hourlyParams": "temperature_2m,windspeed_10m,winddirection_10m,"
                        "cloudcover,precipitation,weather_code,is_day",
        "archiveCutoffDays": 5,
        "radar": {
            "defaultLayer": "precipitationIntensity",
            "dbzRainMin": 7,
            "pastFrames": 7,
        },
    },
    "races": {
        "startedGraceMinutes": 10,
    },
    "liveCapture": {
        "audioWatchdog": {
            "checkIntervalSeconds": 10,
            "staleSeconds": 90,
            "windDownSeconds": 600,
        },
        "signalrWatchdog": {
            "stallSeconds": 60,
        },
        "liveStreamRewindBytes": 65536,
    },
    "audioPdtTracker": {
        "startPollSeconds": 1.0,
        "steadyPollSeconds": 5.0,
        "ffmpegLogTimeoutSeconds": 20.0,
        "startTimeoutSeconds": 60.0,
        "playlistFailTimeoutSeconds": 90,
        "liveStartIndex": 3,
        "subPlaylistResolveRetries": 6,
        "requestTimeoutSeconds": 5,
    },
}


def _assert_old_values_preserved(case, expected, actual, path=""):
    for key, value in expected.items():
        here = f"{path}.{key}" if path else key
        case.assertIn(key, actual, f"setting {here} disappeared from the defaults")
        if isinstance(value, dict):
            case.assertIsInstance(actual[key], dict, f"setting {here} is no longer a dict")
            _assert_old_values_preserved(case, value, actual[key], here)
        else:
            case.assertEqual(actual[key], value, f"default for {here} drifted")


class DefaultsJsonShape(unittest.TestCase):

    def test_defaults_json_file_keeps_every_old_literal_value(self):
        with open(settings_store._DEFAULTS_FILE, encoding="utf-8") as f:
            on_disk = json.load(f)
        _assert_old_values_preserved(self, _EXPECTED_OLD_DEFAULTS, on_disk)

    def test_module_level_DEFAULTS_keeps_every_old_literal_value(self):
        _assert_old_values_preserved(self, _EXPECTED_OLD_DEFAULTS, settings_store.DEFAULTS)

    def test_load_defaults_returns_a_fresh_dict_each_call(self):
        first = settings_store._load_defaults()
        second = settings_store._load_defaults()
        self.assertEqual(first, second)
        self.assertIsNot(first, second)


class DeepMergeAgainstJsonSourcedDefaults(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.sfile = self.home / "settings.json"

    def _patched(self, defaults):
        return (
            mock.patch.object(settings_store, "SETTINGS_FILE", self.sfile),
            mock.patch.object(settings_store, "DATA_HOME", self.home),
            mock.patch.object(settings_store, "DEFAULTS", defaults),
            mock.patch.object(settings_store, "_cache", None),
        )

    def test_sparse_settings_json_fills_in_every_missing_key_from_defaults(self):
        self.sfile.write_text(json.dumps({"ntfy": {"webhookUrl": "example-webhook-value"}}))
        patches = self._patched(_EXPECTED_OLD_DEFAULTS)
        with patches[0], patches[1], patches[2], patches[3]:
            merged = settings_store.load()
        self.assertEqual(merged["ntfy"]["webhookUrl"], "example-webhook-value")
        self.assertEqual(merged["ntfy"]["sessionLive"], True)
        self.assertEqual(merged["debug"], False)
        self.assertEqual(merged["audio"], {"practice": True, "qualifying": True, "race": True})

    def test_new_default_key_is_picked_up_by_old_sparse_settings_json(self):
        self.sfile.write_text(json.dumps({"ntfy": {"webhookUrl": "example-webhook-value"}}))
        upgraded_defaults = dict(_EXPECTED_OLD_DEFAULTS, newFeatureFlag=True)
        patches = self._patched(upgraded_defaults)
        with patches[0], patches[1], patches[2], patches[3]:
            merged = settings_store.load()
        self.assertTrue(merged["newFeatureFlag"])
        self.assertEqual(merged["ntfy"]["webhookUrl"], "example-webhook-value")

    def test_missing_settings_json_resolves_to_defaults_alone(self):
        patches = self._patched(_EXPECTED_OLD_DEFAULTS)
        with patches[0], patches[1], patches[2], patches[3]:
            merged = settings_store.load()
        self.assertEqual(merged, _EXPECTED_OLD_DEFAULTS)


class CorruptDefaultsFileCrashesLoudly(unittest.TestCase):

    def test_malformed_json_raises(self):
        with tempfile.TemporaryDirectory() as d:
            bad_file = Path(d) / "defaults.json"
            bad_file.write_text("{ this is not valid json ]")
            with mock.patch.object(settings_store, "_DEFAULTS_FILE", bad_file):
                with self.assertRaises(RuntimeError) as ctx:
                    settings_store._load_defaults()
        self.assertIn(str(bad_file), str(ctx.exception))

    def test_missing_file_raises(self):
        with tempfile.TemporaryDirectory() as d:
            missing_file = Path(d) / "does_not_exist.json"
            with mock.patch.object(settings_store, "_DEFAULTS_FILE", missing_file):
                with self.assertRaises(RuntimeError):
                    settings_store._load_defaults()

    def test_no_fallback_dict_is_used_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            bad_file = Path(d) / "defaults.json"
            bad_file.write_text("not json at all")
            with mock.patch.object(settings_store, "_DEFAULTS_FILE", bad_file):
                try:
                    result = settings_store._load_defaults()
                except RuntimeError:
                    result = None
                self.assertIsNone(result, "a corrupt defaults file must not resolve to a dict")


class ModuleImportBoundaryCrashesLoudly(unittest.TestCase):

    def setUp(self):
        self.defaults_file = _REPO_ROOT / "app" / "defaults.json"
        self.original_bytes = self.defaults_file.read_bytes()
        self.addCleanup(self._restore)

    def _restore(self):
        self.defaults_file.write_bytes(self.original_bytes)

    def _run_import_in_subprocess(self):
        return subprocess.run(
            [sys.executable, "-c", "import app.settings"],
            cwd=str(_REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_fresh_import_fails_loudly_when_defaults_json_is_malformed(self):
        self.defaults_file.write_text("{ this is not valid json ]")
        result = self._run_import_in_subprocess()
        self.assertNotEqual(
            result.returncode, 0,
            f"import app.settings must fail against a corrupt defaults.json; "
            f"stdout={result.stdout!r} stderr={result.stderr!r}",
        )
        self.assertIn("RuntimeError", result.stderr)
        self.assertIn("Could not load default settings", result.stderr)

    def test_fresh_import_succeeds_against_the_real_unmodified_defaults_json(self):
        result = self._run_import_in_subprocess()
        self.assertEqual(
            result.returncode, 0,
            f"import app.settings must succeed against the real defaults.json; "
            f"stdout={result.stdout!r} stderr={result.stderr!r}",
        )


if __name__ == "__main__":
    unittest.main()
