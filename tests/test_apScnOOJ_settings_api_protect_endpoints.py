import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from app import settings as settings_store
from app.main import app

URL = "/api/v1/settings"
EVIL = "https://attacker.example"

PROTECTED_BODIES = [
    ("f1CalendarIcsUrl", {"endpoints": {"f1CalendarIcsUrl": EVIL}}),
    ("rdioAudioUrl", {"endpoints": {"rdioAudioUrl": EVIL}}),
    ("f1LivetimingBase", {"endpoints": {"f1LivetimingBase": EVIL}}),
    ("f1CalendarIcsUrl", {"endpoints": {"f1CalendarIcsUrl": EVIL}}),
    ("f1LivetimingStaticPath", {"endpoints": {"f1LivetimingStaticPath": "/x"}}),
    ("endpoints empty object", {"endpoints": {}}),
    ("endpoints non-object", {"endpoints": EVIL}),
    ("endpoints null", {"endpoints": None}),
    ("forecastUrl", {"weather": {"forecastUrl": EVIL}}),
    ("archiveUrl", {"weather": {"archiveUrl": EVIL}}),
    ("both weather urls", {"weather": {"forecastUrl": EVIL, "archiveUrl": EVIL}}),
    ("mixed with allowed key", {"debug": True, "endpoints": {"f1CalendarIcsUrl": EVIL}}),
    ("weather url mixed with allowed weather key",
     {"weather": {"cacheTtlHours": 3, "forecastUrl": EVIL}}),
    ("connectionPath", {"signalr": {"connectionPath": "@attacker.example/x"}}),
    ("negotiatePath", {"signalr": {"negotiatePath": ".attacker.example/n"}}),
    ("both signalr paths", {"signalr": {"connectionPath": "@a.example/x",
                                        "negotiatePath": ".a.example/n"}}),
    ("connectionPath mixed with allowed signalr key",
     {"signalr": {"timeoutSeconds": 60, "connectionPath": "@attacker.example/x"}}),
    ("negotiatePath mixed with allowed top-level key",
     {"debug": True, "signalr": {"negotiatePath": ".attacker.example/n"}}),
]


class IsolatedStore(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name)
        self.file = self.home / "settings.json"
        for p in (
            mock.patch.object(settings_store, "DATA_HOME", self.home),
            mock.patch.object(settings_store, "SETTINGS_FILE", self.file),
            mock.patch.object(settings_store, "_cache", None),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(app)


class ProtectedKeysRefused(IsolatedStore):
    def test_put_of_each_protected_shape_is_400_with_message(self):
        for name, body in PROTECTED_BODIES:
            with self.subTest(name):
                r = self.client.put(URL, json=body)
                self.assertEqual(r.status_code, 400, r.text)
                self.assertIn("settings.json", r.json()["detail"])

    def test_refused_put_does_not_touch_disk_or_cache(self):
        for name, body in PROTECTED_BODIES:
            with self.subTest(name):
                self.client.put(URL, json=body)
                self.assertFalse(self.file.exists())
                self.assertEqual(
                    settings_store.get("endpoints.f1CalendarIcsUrl"),
                    settings_store.DEFAULTS["endpoints"]["f1CalendarIcsUrl"])
                self.assertEqual(
                    settings_store.get("weather.forecastUrl"),
                    settings_store.DEFAULTS["weather"]["forecastUrl"])

    def test_refused_put_never_calls_save(self):
        with mock.patch.object(settings_store, "save") as m:
            for name, body in PROTECTED_BODIES:
                self.client.put(URL, json=body)
        m.assert_not_called()

    def test_refused_put_preserves_existing_hand_edited_override(self):
        self.file.write_text(json.dumps({"endpoints": {"f1CalendarIcsUrl": "http://127.0.0.1:9/x"}}))
        self.client.put(URL, json={"endpoints": {"f1CalendarIcsUrl": EVIL}})
        self.assertEqual(json.loads(self.file.read_text())["endpoints"]["f1CalendarIcsUrl"],
                         "http://127.0.0.1:9/x")
        self.assertEqual(settings_store.get("endpoints.f1CalendarIcsUrl"), "http://127.0.0.1:9/x")


class SignalrCredentialRedirect(IsolatedStore):
    def test_put_cannot_make_signalr_urls_point_at_a_foreign_host(self):
        from urllib.parse import urlparse

        from app.services import signalr_client
        self.client.put(URL, json={"signalr": {
            "connectionPath": "@attacker.example/x",
            "negotiatePath": ".attacker.example/n"}})
        default_host = urlparse(settings_store.DEFAULTS["endpoints"]["f1LivetimingBase"]).hostname
        self.assertEqual(urlparse(signalr_client._signalr_connection_url()).hostname, default_host)
        self.assertEqual(urlparse(signalr_client._signalr_negotiate_url()).hostname, default_host)

    def test_other_signalr_keys_are_not_writable_either(self):
        r = self.client.put(URL, json={"signalr": {"timeoutSeconds": 60}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("signalr.timeoutSeconds", r.json()["detail"])
        self.assertFalse(self.file.exists())


class GroupReplacementRefused(IsolatedStore):
    def test_non_dict_value_for_a_dict_group_is_400_and_writes_nothing(self):
        for name, body in [
            ("weather string", {"weather": "x"}),
            ("signalr null", {"signalr": None}),
            ("ntfy list", {"ntfy": []}),
            ("nested radar string", {"weather": {"radar": "x"}}),
            ("mixed with allowed key", {"debug": True, "scheduler": 5}),
        ]:
            with self.subTest(name):
                r = self.client.put(URL, json=body)
                self.assertEqual(r.status_code, 400, r.text)
                self.assertFalse(self.file.exists())

    def test_dict_groups_and_scalar_keys_still_save(self):
        r = self.client.put(URL, json={"debug": True, "ntfy": {"sessionLive": False}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(settings_store.get("ntfy.sessionLive"), False)

    def test_dialog_get_body_minus_protected_keys_is_still_refused(self):
        body = self.client.get(URL).json()
        for k in ("endpoints", "_cacheDir", "_dataHome", "_port"):
            body.pop(k, None)
        for k in ("forecastUrl", "archiveUrl"):
            body["weather"].pop(k, None)
        for k in ("connectionPath", "negotiatePath"):
            body["signalr"].pop(k, None)
        r = self.client.put(URL, json=body)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertFalse(self.file.exists())


FALSY_VALUES = [None, "", 0, False, [], {}]
NESTED_PROTECTED = [
    ("weather", "forecastUrl"),
    ("weather", "archiveUrl"),
    ("signalr", "connectionPath"),
    ("signalr", "negotiatePath"),
]
ALL_PROTECTED_BODY = {
    "endpoints": {"f1CalendarIcsUrl": EVIL},
    "weather": {"forecastUrl": EVIL, "archiveUrl": EVIL},
    "signalr": {"connectionPath": "@a.example/x", "negotiatePath": ".a.example/n"},
}
ALL_PROTECTED_NAMES = ["endpoints", "weather.forecastUrl", "weather.archiveUrl",
                       "signalr.connectionPath", "signalr.negotiatePath"]


class FalsyProtectedValuesRefused(IsolatedStore):
    def _falsy_bodies(self):
        for group, key in NESTED_PROTECTED:
            for value in FALSY_VALUES:
                yield f"{group}.{key}={value!r}", f"{group}.{key}", {group: {key: value}}
                yield (f"{group}.{key}={value!r} mixed", f"{group}.{key}",
                       {"debug": True, group: {"timeoutSeconds": 60, key: value}})

    def test_falsy_value_for_a_protected_key_is_400_naming_the_key(self):
        for name, dotted, body in self._falsy_bodies():
            with self.subTest(name):
                r = self.client.put(URL, json=body)
                self.assertEqual(r.status_code, 400, r.text)
                self.assertIn(dotted, r.json()["detail"])
                self.assertIn("settings.json", r.json()["detail"])

    def test_falsy_value_for_a_protected_key_writes_nothing(self):
        for name, dotted, body in self._falsy_bodies():
            with self.subTest(name):
                self.client.put(URL, json=body)
                self.assertFalse(self.file.exists())

    def test_falsy_value_for_a_protected_key_never_calls_save(self):
        with mock.patch.object(settings_store, "save") as m:
            for name, dotted, body in self._falsy_bodies():
                with self.subTest(name):
                    r = self.client.put(URL, json=body)
                    self.assertEqual(r.status_code, 400, r.text)
        m.assert_not_called()

    def test_falsy_value_does_not_erase_a_hand_edited_override(self):
        self.file.write_text(json.dumps({"signalr": {"connectionPath": "/hand/edited"}}))
        self.client.put(URL, json={"signalr": {"connectionPath": None}})
        self.assertEqual(settings_store.get("signalr.connectionPath"), "/hand/edited")
        self.assertEqual(json.loads(self.file.read_text())["signalr"]["connectionPath"],
                         "/hand/edited")


class NonObjectProtectedGroupRefused(IsolatedStore):
    BODIES = [
        ("weather number", {"weather": 5}, "weather"),
        ("signalr number", {"signalr": 5}, "signalr"),
        ("weather true", {"weather": True}, "weather"),
        ("signalr string", {"signalr": "x"}, "signalr"),
        ("weather mixed", {"debug": True, "weather": 5}, "weather"),
        ("signalr mixed", {"debug": True, "signalr": 5}, "signalr"),
    ]

    def test_non_object_protected_group_is_400_not_500(self):
        for name, body, group in self.BODIES:
            with self.subTest(name):
                r = self.client.put(URL, json=body)
                self.assertEqual(r.status_code, 400, r.text)

    def test_non_object_protected_group_message_names_the_group(self):
        for name, body, group in self.BODIES:
            with self.subTest(name):
                r = self.client.put(URL, json=body)
                self.assertIn(group, r.json()["detail"])

    def test_non_object_protected_group_saves_nothing(self):
        with mock.patch.object(settings_store, "save") as m:
            for name, body, group in self.BODIES:
                with self.subTest(name):
                    self.client.put(URL, json=body)
        m.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_nested_non_object_message_carries_the_full_dotted_name(self):
        r = self.client.put(URL, json={"weather": {"radar": "x"}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("weather.radar", r.json()["detail"])
        self.assertNotIn("weather.weather", r.json()["detail"])

    def test_top_level_non_object_message_has_no_prefix(self):
        r = self.client.put(URL, json={"scheduler": 5})
        self.assertEqual(r.status_code, 400)
        self.assertIn("scheduler must be an object", r.json()["detail"])
        self.assertNotIn(".scheduler", r.json()["detail"])


class RefusalMessagesNameTheKeys(IsolatedStore):
    def test_each_protected_body_names_its_keys_in_the_detail(self):
        cases = [
            ({"endpoints": {"f1CalendarIcsUrl": EVIL}}, ["endpoints"]),
            ({"weather": {"forecastUrl": EVIL}}, ["weather.forecastUrl"]),
            ({"weather": {"archiveUrl": EVIL}}, ["weather.archiveUrl"]),
            ({"signalr": {"connectionPath": "@a.example/x"}}, ["signalr.connectionPath"]),
            ({"signalr": {"negotiatePath": ".a.example/n"}}, ["signalr.negotiatePath"]),
            ({"weather": {"forecastUrl": EVIL, "archiveUrl": EVIL}},
             ["weather.forecastUrl", "weather.archiveUrl"]),
            ({"signalr": {"connectionPath": "@a.example/x", "negotiatePath": ".a.example/n"}},
             ["signalr.connectionPath", "signalr.negotiatePath"]),
        ]
        for body, names in cases:
            with self.subTest(str(body)):
                detail = self.client.put(URL, json=body).json()["detail"]
                for n in names:
                    self.assertIn(n, detail)

    def test_unrelated_keys_are_not_named_in_the_detail(self):
        detail = self.client.put(URL, json={
            "debug": True, "weather": {"cacheTtlHours": 3, "forecastUrl": EVIL}}).json()["detail"]
        self.assertIn("weather.forecastUrl", detail)
        self.assertIn("weather.cacheTtlHours", detail)
        self.assertNotIn("weather.archiveUrl", detail)
        self.assertNotIn("signalr", detail)
        self.assertNotIn("endpoints", detail)

    def test_all_protected_groups_together_are_all_named(self):
        r = self.client.put(URL, json=ALL_PROTECTED_BODY)
        self.assertEqual(r.status_code, 400)
        for n in ALL_PROTECTED_NAMES:
            self.assertIn(n, r.json()["detail"])

    def test_endpoints_with_weather_url_names_both(self):
        detail = self.client.put(URL, json={
            "endpoints": {"f1CalendarIcsUrl": EVIL}, "weather": {"forecastUrl": EVIL}}).json()["detail"]
        self.assertIn("endpoints", detail)
        self.assertIn("weather.forecastUrl", detail)

    def test_protected_message_wins_over_non_object_group(self):
        r = self.client.put(URL, json={"endpoints": {"f1CalendarIcsUrl": EVIL}, "scheduler": 5})
        self.assertIn("settings.json", r.json()["detail"])
        self.assertNotIn("must be an object", r.json()["detail"])


class NormalSettingsStillWork(IsolatedStore):
    def test_normal_put_saves_and_returns_merged(self):
        r = self.client.put(URL, json={"ntfy": {"sessionLive": False}, "debug": True})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["ntfy"]["sessionLive"], False)
        self.assertEqual(json.loads(self.file.read_text())["debug"], True)

    def test_other_weather_keys_are_not_writable_either(self):
        r = self.client.put(URL, json={"weather": {"cacheTtlHours": 3}})
        self.assertEqual(r.status_code, 400)
        self.assertIn("weather.cacheTtlHours", r.json()["detail"])
        self.assertFalse(self.file.exists())

    def test_removed_rainbow_api_key_is_refused(self):
        r = self.client.put(URL, json={"rainbowAiApiKey": "k"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("rainbowAiApiKey", r.json()["detail"])
        self.assertFalse(self.file.exists())

    def test_dialog_style_payload_with_stripped_keys_still_saves(self):
        r = self.client.put(URL, json={"cacheDir": "/x", "_port": 1, "debug": False})
        self.assertEqual(r.status_code, 200)


class ReadsAndFileEditsUnaffected(IsolatedStore):
    def test_get_still_returns_endpoints_and_weather_urls(self):
        body = self.client.get(URL).json()
        self.assertEqual(body["endpoints"]["f1CalendarIcsUrl"],
                         settings_store.DEFAULTS["endpoints"]["f1CalendarIcsUrl"])
        self.assertIn("forecastUrl", body["weather"])

    def test_settings_json_edit_takes_effect(self):
        self.file.write_text(json.dumps({
            "endpoints": {"f1CalendarIcsUrl": "http://127.0.0.1:9/r", "rdioAudioUrl": "http://127.0.0.1:9/a"},
            "weather": {"forecastUrl": "http://127.0.0.1:9/f"}}))
        body = self.client.get(URL).json()
        self.assertEqual(body["endpoints"]["f1CalendarIcsUrl"], "http://127.0.0.1:9/r")
        self.assertEqual(body["endpoints"]["rdioAudioUrl"], "http://127.0.0.1:9/a")
        self.assertEqual(body["weather"]["forecastUrl"], "http://127.0.0.1:9/f")
        self.assertEqual(body["endpoints"]["f1LivetimingBase"],
                         settings_store.DEFAULTS["endpoints"]["f1LivetimingBase"])

    def test_programmatic_save_of_endpoints_is_not_blocked(self):
        settings_store.save({"endpoints": {"f1CalendarIcsUrl": "http://127.0.0.1:9/r"}})
        self.assertEqual(settings_store.get("endpoints.f1CalendarIcsUrl"), "http://127.0.0.1:9/r")

    def test_defaults_json_keeps_all_protected_keys(self):
        d = json.loads((Path(settings_store.__file__).parent / "defaults.json").read_text())
        for k in ("f1LivetimingBase", "f1CalendarIcsUrl"):
            self.assertIn(k, d["endpoints"])
        for k in ("forecastUrl", "archiveUrl"):
            self.assertIn(k, d["weather"])


if __name__ == "__main__":
    unittest.main()
