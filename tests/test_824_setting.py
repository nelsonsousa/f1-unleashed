import json
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app import settings as settings_store
from tests._settings_hardening_support import REPO_ROOT, URL, Store, nest

KEY = "metrics.clientBeacon"


@pytest.fixture
def store(tmp_path, monkeypatch):
    return Store(tmp_path, monkeypatch)


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app)


def accepted_control(client, store):
    r = client.put(URL, json=nest(KEY, True))
    assert r.status_code == 200, r.text
    return store.snapshot()


def test_key_is_in_writable_settings_with_type_bool():
    from app.routers.settings import WRITABLE_SETTINGS
    assert WRITABLE_SETTINGS.get(KEY) == "bool"


def test_shipped_default_is_on():
    assert settings_store.DEFAULTS["metrics"]["clientBeacon"] is True


def test_get_settings_reports_the_flag_on_for_a_fresh_install(client, store):
    assert client.get(URL).json()["metrics"]["clientBeacon"] is True


@pytest.mark.parametrize("value", [True, False])
def test_put_accepts_a_boolean_and_persists_it_without_a_restart(client, store, value):
    r = client.put(URL, json=nest(KEY, value))
    assert r.status_code == 200, r.text
    assert client.get(URL).json()["metrics"]["clientBeacon"] is value
    assert store.read()["metrics"]["clientBeacon"] is value


@pytest.mark.parametrize("bad", [1, 0, "true", "false", None, [], {}, 1.0])
def test_put_rejects_a_non_boolean_naming_the_key_and_changes_nothing(client, store, bad):
    before = accepted_control(client, store)
    r = client.put(URL, json=nest(KEY, bad))
    assert r.status_code == 400, r.text
    assert "clientBeacon" in json.dumps(r.json()["detail"])
    assert store.snapshot() == before


def test_put_rejects_any_other_key_under_metrics(client, store):
    before = accepted_control(client, store)
    for body in ({"metrics": {"retentionDays": 3}}, {"metrics": {"clientBeacon": True, "capMb": 5}}, {"metrics.clientBeacon": True}):
        r = client.put(URL, json=body)
        assert r.status_code == 400, (body, r.text)
        assert store.snapshot() == before


def test_put_rejects_a_non_object_metrics_group(client, store):
    before = accepted_control(client, store)
    for bad in (5, True, "x", [], None):
        r = client.put(URL, json={"metrics": bad})
        assert r.status_code == 400, (bad, r.text)
        assert "metrics" in json.dumps(r.json()["detail"])
        assert store.snapshot() == before


def test_mixed_valid_and_invalid_keys_apply_nothing(client, store):
    before = accepted_control(client, store)
    r = client.put(URL, json={"metrics": {"clientBeacon": False}, "bogusKey": 1})
    assert r.status_code == 400
    assert store.snapshot() == before


def test_dialog_schema_lists_the_key_as_a_bool():
    if shutil.which("node") is None:
        pytest.skip("node not available")
    script = (
        "import { loadFile } from './tests/helpers/load_file.mjs';"
        "const m = loadFile('static/js/settings.js');"
        "console.log(JSON.stringify(m.SETTINGS_SCHEMA.flatMap((s) => s.fields)));"
    )
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=REPO_ROOT,
                         capture_output=True, text=True, timeout=60, check=True)
    fields = {f["key"]: f["type"] for f in json.loads(out.stdout)}
    assert fields.get(KEY) == "bool"
