import pytest
from fastapi.testclient import TestClient

from app import settings as settings_store
from app.main import app
from app.routers.settings import WRITABLE_SETTINGS
from tests._settings_hardening_support import Store

REMOVED = ("weatherStopDelayMinutes", "radarWindowHoursAfter")


@pytest.fixture
def store(tmp_path, monkeypatch):
    return Store(tmp_path, monkeypatch)


def test_removed_keys_absent_from_defaults_and_allowlist():
    for k in REMOVED:
        assert k not in settings_store.DEFAULTS["scheduler"]
        assert f"scheduler.{k}" not in WRITABLE_SETTINGS


def test_stale_keys_in_saved_file_do_not_break_load_or_get(store):
    store.write({"scheduler": {"weatherStopDelayMinutes": 9, "radarWindowHoursAfter": 7,
                               "pollNearSeconds": 123}})
    loaded = settings_store.load()
    assert loaded["scheduler"]["pollNearSeconds"] == 123
    assert loaded["scheduler"]["serverReadyGraceSeconds"] == 5
    client = TestClient(app)
    assert client.get("/api/v1/settings").status_code == 200


def test_stale_keys_in_saved_file_do_not_block_valid_save(store):
    store.write({"scheduler": {"weatherStopDelayMinutes": 9, "radarWindowHoursAfter": 7}})
    client = TestClient(app)
    r = client.put("/api/v1/settings", json={"scheduler": {"pollNearSeconds": 200}})
    assert r.status_code == 200
    assert store.read()["scheduler"]["pollNearSeconds"] == 200


def test_writing_removed_key_is_rejected(store):
    client = TestClient(app)
    r = client.put("/api/v1/settings", json={"scheduler": {"weatherStopDelayMinutes": 3}})
    assert r.status_code == 400
