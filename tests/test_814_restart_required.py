import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from app.routers import settings as settings_router
from tests._settings_hardening_support import URL, Store

KEY = "_restartRequired"


@pytest.fixture
def store(tmp_path, monkeypatch):
    return Store(tmp_path, monkeypatch)


@pytest.fixture
def client():
    return TestClient(app)


def put(client, body):
    r = client.put(URL, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_changing_debug_is_reported(client, store):
    store.write({"debug": False})
    assert put(client, {"debug": True})[KEY] == ["debug"]


def test_changing_the_startup_grace_is_reported(client, store):
    store.write({})
    body = {"scheduler": {"serverReadyGraceSeconds": 11}}
    assert put(client, body)[KEY] == ["scheduler.serverReadyGraceSeconds"]


def test_unchanged_restart_keys_are_not_reported(client, store):
    store.write({"debug": True, "scheduler": {"serverReadyGraceSeconds": 5}})
    body = {"debug": True, "scheduler": {"serverReadyGraceSeconds": 5.0}}
    assert put(client, body)[KEY] == []


def test_changing_a_live_key_is_not_reported(client, store):
    store.write({})
    assert put(client, {"audio": {"race": False}})[KEY] == []


def test_a_session_mode_key_is_not_reported(client, store, monkeypatch):
    store.write({})
    monkeypatch.setitem(settings_router.APPLY_MODES, "audio.race", "session")
    assert put(client, {"audio": {"race": False}})[KEY] == []


def test_the_report_is_never_stored_and_get_has_no_such_key(client, store):
    store.write({})
    put(client, {KEY: ["debug"], "teamRadioAutoplay": True})
    assert KEY not in store.read()
    assert KEY not in client.get(URL).json()


def test_every_writable_key_has_one_valid_apply_mode():
    assert set(settings_router.APPLY_MODES) == set(settings_router.WRITABLE_SETTINGS)
    assert set(settings_router.APPLY_MODES.values()) <= {"live", "session", "restart"}


def test_the_restart_set():
    restart = {k for k, v in settings_router.APPLY_MODES.items() if v == "restart"}
    assert restart == {"debug", "scheduler.serverReadyGraceSeconds"}


def test_saved_debug_does_not_reach_the_running_process(client, store):
    store.write({"debug": config.REPLAY_DEBUG})
    before = config.REPLAY_DEBUG
    put(client, {"debug": not before})
    assert config.REPLAY_DEBUG is before
