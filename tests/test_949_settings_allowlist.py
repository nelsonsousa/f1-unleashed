"""949 settings allowlist."""
import copy
import json
import logging
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import settings as settings_store
from app.main import app
from tests._settings_hardening_support import (
    EVIL_URL, HOOK_EVIL, HOOK_NAME, HOOK_PATH,
    HOOK_SCHEMELESS, HOOK_SENTINEL,
    REPO_ROOT, SECTION_C, SECTION_D, SERVER_MANAGED, TABLE_A, URL, Store,
    dialog_body, get_path, has_path, leaves, materialised_install, nest,
)


@pytest.fixture
def store(tmp_path, monkeypatch):
    return Store(tmp_path, monkeypatch)


@pytest.fixture
def client():
    return TestClient(app)


def put_refused(client, store, body, *, status=400, raw=None):
    before = store.snapshot()
    if raw is not None:
        r = client.put(URL, content=raw, headers={"content-type": "application/json"})
    else:
        r = client.put(URL, json=body)
    assert r.status_code == status, r.text
    assert store.snapshot() == before, "a refused request changed the file or the effective settings"
    return r



def test_dialog_shaped_put_with_every_table_a_key_is_accepted_and_persisted(client, store):
    body = dialog_body()
    r = client.put(URL, json=body)
    assert r.status_code == 200, r.text
    got = client.get(URL).json()
    for key, tag in TABLE_A.items():
        if tag != "secret":
            assert get_path(got, key) == get_path(body, key), key


def test_dialog_shaped_put_accepts_empty_lists_empty_webhook_and_odd_numbers(client, store):
    body = dialog_body({
        "alerts.favouriteDrivers": [], "alerts.favouriteTeams": [],
        "topics.common": [], "topics.raceOnly": [],
        HOOK_PATH: "",
        "ntfy.preSessionLeadMinutes": -5,
        "auth.expiryWarningHours": 0,
        "scheduler.pollNearSeconds": 1.5,
        "scheduler.pollDefaultSeconds": 30,
        "debug": False,
    })
    r = client.put(URL, json=body)
    assert r.status_code == 200, r.text
    got = client.get(URL).json()
    assert got["alerts"]["favouriteDrivers"] == []
    assert got["ntfy"][HOOK_NAME] == ""
    assert got["ntfy"]["preSessionLeadMinutes"] == -5
    assert got["scheduler"]["pollNearSeconds"] == 1.5


def test_webhook_value_is_accepted_when_a_url(client, store):
    r = client.put(URL, json=dialog_body({HOOK_PATH: "https://example.invalid/t"}))
    assert r.status_code == 200, r.text
    assert client.get(URL).json()["ntfy"][HOOK_NAME] == "https://example.invalid/t"


def _schema_dotted_keys_from_dialog():
    if shutil.which("node") is None:
        pytest.skip("node not available")
    script = (
        "import { loadFile } from './tests/helpers/load_file.mjs';"
        "const m = loadFile('static/js/settings.js');"
        "console.log(JSON.stringify(m.SETTINGS_SCHEMA));"
    )
    out = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=REPO_ROOT, capture_output=True, text=True, timeout=60, check=True)
    schema = json.loads(out.stdout)
    keys = {}
    for section in schema:
        for f in section["fields"]:
            t, k = f["type"], f["key"]
            if t in ("readonly", "cacheDir"):
                continue
            if t == "perType":
                for sub in ("practice", "qualifying", "race"):
                    keys[f"{k}.{sub}"] = "bool"
            else:
                keys[k] = {"bool": "bool", "num": "number", "text": "string",
                           "csv": "string_list", "password": "secret"}[t]
    return keys


def test_dialog_schema_keys_equal_the_spec_table_a():
    assert _schema_dotted_keys_from_dialog() == TABLE_A


def test_put_built_from_the_dialog_schema_is_accepted(client, store):
    schema_keys = _schema_dotted_keys_from_dialog()
    body: dict = {}
    from tests._settings_hardening_support import VALUE_FOR_TAG, deep_merge
    for key, tag in schema_keys.items():
        deep_merge(body, nest(key, copy.deepcopy(VALUE_FOR_TAG[tag])))
    r = client.put(URL, json=body)
    assert r.status_code == 200, r.text


def test_writable_settings_table_equals_the_dialog_schema():
    from app.routers.settings import WRITABLE_SETTINGS
    assert dict(WRITABLE_SETTINGS) == _schema_dotted_keys_from_dialog()


def test_writable_settings_table_equals_the_spec_pin():
    from app.routers.settings import WRITABLE_SETTINGS
    assert dict(WRITABLE_SETTINGS) == TABLE_A
    assert len(WRITABLE_SETTINGS) == 32


def test_writable_settings_agree_with_defaults_json_types():
    from app.routers.settings import WRITABLE_SETTINGS
    defaults = dict(leaves(settings_store.DEFAULTS))
    not_in_defaults = {"topics.common", "topics.raceOnly"}
    for key, tag in WRITABLE_SETTINGS.items():
        if key in not_in_defaults:
            assert key not in defaults
            continue
        value = defaults[key]
        ok = {
            "bool": type(value) is bool,
            "number": isinstance(value, (int, float)) and not isinstance(value, bool),
            "string": isinstance(value, str),
            "secret": isinstance(value, str),
            "string_list": isinstance(value, list) and all(isinstance(x, str) for x in value),
        }[tag]
        assert ok, f"{key}: default {value!r} does not fit tag {tag}"



def _detail(r):
    d = r.json()["detail"]
    return d if isinstance(d, str) else json.dumps(d)


def test_unknown_keys_are_400_naming_each_and_saving_nothing(client, store):
    cases = [
        ({"foo": 1}, ["foo"]),
        ({"scheduler": {"newKey": 1}}, ["scheduler.newKey"]),
        ({"Endpoints": {}}, ["Endpoints"]),
        ({"endpoints ": 1}, ["endpoints"]),
        ({"Debug": True}, ["Debug"]),
        ({"ntfy": {HOOK_NAME + " ": "x"}}, [HOOK_NAME]),
        ({"signalr.connectionPath": "/x"}, ["signalr.connectionPath"]),
        ({HOOK_PATH: "x"}, [HOOK_PATH]),
    ]
    for body, names in cases:
        r = put_refused(client, store, body)
        for n in names:
            assert n in _detail(r), (body, r.text)


def test_unknown_keys_alongside_allowed_keys_merge_nothing(client, store):
    r = put_refused(client, store, {"debug": True, "foo": 1})
    assert "foo" in _detail(r)
    assert not store.file.exists()


def test_every_unknown_key_in_a_large_body_is_named_untruncated(client, store):
    body = {f"k{i:02d}": i for i in range(50)}
    r = put_refused(client, store, body)
    for name in body:
        assert name in _detail(r), name


def test_each_defaults_json_key_outside_the_dialog_is_refused_by_name(client, store):
    defaults = dict(leaves(settings_store.DEFAULTS))
    outside = [k for k in defaults
               if k not in TABLE_A and k not in SERVER_MANAGED]
    assert len(outside) > 60
    failures = []
    for key in outside:
        before = store.snapshot()
        r = client.put(URL, json=nest(key, defaults[key]))
        if r.status_code != 400 or key not in _detail(r) or store.snapshot() != before:
            failures.append((key, r.status_code))
    assert not failures, failures


def test_each_retired_stored_key_is_refused_by_name(client, store):
    failures = []
    for key in SECTION_D:
        before = store.snapshot()
        r = client.put(URL, json=nest(key, 5))
        if r.status_code != 400 or key not in _detail(r) or store.snapshot() != before:
            failures.append((key, r.status_code))
    assert not failures, failures



def test_each_protected_url_key_is_refused_alone_and_mixed(client, store):
    failures = []
    for key in SECTION_C:
        before = store.snapshot()
        r = client.put(URL, json=nest(key, EVIL_URL))
        if r.status_code != 400 or store.snapshot() != before:
            failures.append(("alone", key, r.status_code))
        r = client.put(URL, json={"debug": True, **nest(key, EVIL_URL)})
        if r.status_code != 400 or store.snapshot() != before:
            failures.append(("mixed", key, r.status_code))
    assert not failures, failures


def test_protected_groups_with_non_object_values_are_refused(client, store):
    for body in ({"endpoints": "x"}, {"endpoints": None}, {"weather": "x"},
                 {"signalr": 5}, {"endpoints": {"rdioAudioUrl": EVIL_URL}}):
        put_refused(client, store, body)



BAD_VALUES = {
    "bool": [1, 0, "true", None, [], {}],
    "number": [True, False, "5", None, [], {}],
    "string": [5, True, None, [], {}],
    "string_list": ["NOR", ["NOR", 5], [None], {"a": 1}, None],
    "secret": [5, True, [], {}, "two words", "line\nbreak"],
}


def test_wrong_typed_values_are_400_naming_the_key(client, store):
    failures = []
    for key, tag in TABLE_A.items():
        for bad in BAD_VALUES[tag]:
            before = store.snapshot()
            r = client.put(URL, json=nest(key, bad))
            if r.status_code != 400 or key.split(".")[-1] not in _detail(r) \
                    or store.snapshot() != before:
                failures.append((key, bad, r.status_code))
    assert not failures, failures[:10]


def test_non_finite_numbers_are_400(client, store):
    for token in ("NaN", "Infinity", "-Infinity"):
        raw = ('{"auth":{"expiryWarningHours":%s}}' % token).encode()
        r = put_refused(client, store, None, raw=raw)
        assert "expiryWarningHours" in _detail(r)


def test_non_object_groups_are_400_naming_the_group(client, store):
    for group in ("scheduler", "ntfy", "alerts", "audio", "auth", "topics"):
        for bad in (5, True, "x", [], None):
            r = put_refused(client, store, {group: bad})
            assert group in _detail(r), (group, bad)



def test_webhook_accepts_any_string_including_schemeless_and_odd_schemes(client, store):
    for value in ("", HOOK_SCHEMELESS, "file:///etc/hosts", "http://10.0.0.1/x", "gopher://x.invalid"):
        r = client.put(URL, json={"ntfy": {HOOK_NAME: value}})
        assert r.status_code == 200, (value, r.text)
        assert store.stored_hook() == value


def test_webhook_rejects_non_strings(client, store):
    for bad in (5, None, True, [], {}):
        r = put_refused(client, store, {"ntfy": {HOOK_NAME: bad}})
        assert HOOK_NAME in _detail(r)



def test_server_managed_fields_are_ignored_not_persisted(client, store):
    body = {"cacheDir": "/evil", "_cacheDir": "/evil", "_dataDir": "/evil",
            "_dataHome": "/evil", "_port": 9999, "debug": True}
    r = client.put(URL, json=body)
    assert r.status_code == 200, r.text
    stored = store.read()
    for key in SERVER_MANAGED:
        if key == "cacheDir":
            assert stored.get("cacheDir") != "/evil"
        else:
            assert key not in stored, key
    assert stored["debug"] is True



def test_whole_get_body_put_back_is_400_naming_url_and_retired_keys(client, store):
    store.write(materialised_install())
    store.snapshot()
    body = client.get(URL).json()
    before = store.snapshot()
    r = client.put(URL, json=body)
    assert r.status_code == 400, r.text
    detail = _detail(r)
    for name in ("endpoints", "weather.forecastUrl", "weather.archiveUrl",
                 "signalr.connectionPath", "signalr.negotiatePath"):
        assert name in detail, name
    assert "rdioAudioUrl" in detail
    assert "postChequeredGraceMinutes" in detail
    assert store.snapshot() == before



def _url_shaped_default_leaves():
    out = {}
    for key, value in leaves(settings_store.DEFAULTS):
        last = key.split(".")[-1]
        if (last.endswith(("Url", "Path", "Base")) or key.startswith("endpoints")
                or (isinstance(value, str) and value.startswith(("http://", "https://", "/")))):
            out[key] = value
    return out


def test_every_url_shaped_defaults_leaf_is_refused_except_the_webhook(client, store):
    url_leaves = _url_shaped_default_leaves()
    assert len(url_leaves) >= 9
    exempt = {HOOK_PATH}
    failures = []
    for key, value in url_leaves.items():
        if key in exempt:
            continue
        before = store.snapshot()
        r = client.put(URL, json=nest(key, value))
        if r.status_code != 400 or store.snapshot() != before:
            failures.append((key, r.status_code))
    assert not failures, failures
    assert set(url_leaves) & set(TABLE_A) == exempt


def test_the_denylist_structure_is_removed():
    import app.routers.settings as settings_router
    assert not hasattr(settings_router, "_PROTECTED_NESTED_KEYS")



def test_refused_bodies_never_call_save(client, store, monkeypatch):
    calls = []
    monkeypatch.setattr(settings_store, "save", lambda u: calls.append(u) or {})
    bodies = [{"foo": 1}, {"debug": "x"}, {"scheduler": 5}, {"endpoints": {"f1CalendarIcsUrl": EVIL_URL}},
              nest("scheduler.pollNearSeconds", True), {"debug": True, "unknownKey": 2}]
    for body in bodies:
        r = client.put(URL, json=body)
        assert r.status_code == 400, (body, r.text)
    assert calls == []


def test_400_detail_never_reflects_submitted_values(client, store):
    body = {"foo": "VALUE-SENTINEL-949", "debug": "VALUE-SENTINEL-949b"}
    r = client.put(URL, json=body)
    assert r.status_code == 400, r.text
    assert "VALUE-SENTINEL-949" not in r.text


def _type_error_bodies():
    sentinel = "-".join(["reflect", "sentinel", "t7k2"])
    return sentinel, [
        {"debug": sentinel},
        {"scheduler": {"pollNearSeconds": sentinel}},
        {"ntfy": {HOOK_NAME: {"inner": sentinel}}},
        {"ntfy": sentinel},
        {"alerts": {"favouriteDrivers": [sentinel, 3]}},
    ]


def test_type_error_400_detail_never_reflects_a_wrong_typed_value(client, store):
    sentinel, bodies = _type_error_bodies()
    for body in bodies:
        r = client.put(URL, json=body)
        assert r.status_code == 400, (body, r.text)
        assert sentinel not in r.text, body
        assert "must be" in r.json()["detail"], body



def test_accepted_put_preserves_every_stored_non_allowlisted_leaf(client, store):
    install = materialised_install()
    store.write(install)
    r = client.put(URL, json=dialog_body())
    assert r.status_code == 200, r.text
    after = store.read()
    for key, value in leaves(install):
        if key in TABLE_A or key in SERVER_MANAGED:
            continue
        assert has_path(after, key), key
        assert get_path(after, key) == value, key
    assert after["scheduler"]["postChequeredGraceMinutes"] == 7
    assert after["endpoints"]["rdioAudioUrl"] == "https://retired.example/audio"
    assert after["cacheDir"] == "/stored/cache"


def test_get_still_returns_stored_retired_and_url_keys(client, store):
    store.write(materialised_install())
    got = client.get(URL).json()
    assert got["endpoints"]["rdioAudioUrl"] == "https://retired.example/audio"
    assert got["scheduler"]["postChequeredGraceMinutes"] == 7
    assert got["endpoints"]["f1CalendarIcsUrl"] == settings_store.DEFAULTS["endpoints"]["f1CalendarIcsUrl"]




def test_dialog_resend_of_a_stored_schemeless_webhook_is_accepted(client, store):
    store.write({"ntfy": {HOOK_NAME: HOOK_SCHEMELESS}})
    r = client.put(URL, json=dialog_body({HOOK_PATH: HOOK_SCHEMELESS}))
    assert r.status_code == 200, r.text
    assert store.stored_hook() == HOOK_SCHEMELESS



def _sentinel_bodies():
    both = {"ntfy": {HOOK_NAME: HOOK_SENTINEL}}
    unknown = copy.deepcopy(both)
    unknown["foo"] = 1
    wrong = copy.deepcopy(both)
    wrong["debug"] = "x"
    return [unknown, wrong]


@pytest.mark.parametrize("extra_headers,expected", [
    ({}, 400),
    ({"origin": "https://evil.example"}, 403),
    ({"host": "evil.example"}, 400),
])
def test_secret_values_are_never_reflected_or_logged(client, store, caplog, extra_headers, expected):
    caplog.set_level(logging.DEBUG)
    for body in _sentinel_bodies():
        r = client.put(URL, json=body, headers=extra_headers)
        assert r.status_code == expected, (extra_headers, r.status_code, r.text)
        assert HOOK_SENTINEL not in r.text
    for rec in caplog.records:
        text = rec.getMessage() + (rec.exc_text or "")
        assert HOOK_SENTINEL not in text



def test_put_with_a_foreign_or_null_origin_is_403_and_changes_nothing(client, store):
    store.write({"ntfy": {HOOK_NAME: HOOK_SCHEMELESS}})
    for origin in ("https://evil.example", "null"):
        before = store.snapshot()
        r = client.put(URL, json=dialog_body({HOOK_PATH: HOOK_EVIL}),
                       headers={"origin": origin})
        assert r.status_code == 403, (origin, r.status_code, r.text)
        assert store.snapshot() == before


def test_put_with_no_origin_or_own_origin_still_works(client, store):
    assert client.put(URL, json=dialog_body()).status_code == 200
    r = client.put(URL, json=dialog_body(), headers={"origin": "http://localhost:1950"})
    assert r.status_code == 200, r.text


def test_put_with_a_foreign_host_is_400_and_keys_unchanged(client, store):
    store.write({"ntfy": {HOOK_NAME: HOOK_SCHEMELESS}})
    before = store.snapshot()
    r = client.put(URL, json={"ntfy": {HOOK_NAME: HOOK_EVIL}},
                   headers={"host": "evil.example"})
    assert r.status_code == 400, r.text
    assert store.snapshot() == before
    assert store.stored_hook() == HOOK_SCHEMELESS



def test_webhook_cannot_travel_with_a_repointed_base(client, store):
    store.write({"endpoints": {"f1CalendarIcsUrl": "http://127.0.0.1:9/r"}})
    before = store.snapshot()
    r = client.put(URL, json={"ntfy": {HOOK_NAME: HOOK_EVIL}, "endpoints": {"f1CalendarIcsUrl": EVIL_URL}})
    assert r.status_code == 400, r.text
    assert store.snapshot() == before
    assert settings_store.get("endpoints.f1CalendarIcsUrl") == "http://127.0.0.1:9/r"
    assert store.stored_hook() != HOOK_EVIL
