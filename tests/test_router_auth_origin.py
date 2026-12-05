import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import app.routers.auth as auth_router
from app import settings as settings_store
from app.main import _HostGuardMiddleware
from app.services import gui_login

app = FastAPI()
app.add_middleware(_HostGuardMiddleware)
app.include_router(auth_router.router, prefix="/api/v1/auth")

FOREIGN = "http://evil.example.com"
SAME = "http://testserver"
EXTRA_HOST = "f1.example.org"

LOGIN = "/api/v1/auth/browser-login"
LOGOUT = "/api/v1/auth/logout"
CANCEL = "/api/v1/auth/browser-login/abc123"
STATUS = "/api/v1/auth/status"
LOGIN_STATUS = "/api/v1/auth/browser-login/abc123/status"


class Calls:
    def __init__(self):
        self.start = 0
        self.logout = 0
        self.cancel = []
        self.slot_taken = False


@pytest.fixture
def calls(monkeypatch):
    c = Calls()

    async def start_attempt():
        if c.slot_taken:
            raise gui_login.AttemptInProgress("busy")
        c.start += 1
        c.slot_taken = True
        return {"attempt_id": "abc123", "vnc_path_prefix": "/api/v1/auth/vnc/abc123"}

    async def cancel_attempt(attempt_id):
        c.cancel.append(attempt_id)
        return True

    def logout():
        c.logout += 1
        return {"success": True, "message": "Logged out successfully"}

    monkeypatch.setattr(gui_login, "start_attempt", start_attempt)
    monkeypatch.setattr(gui_login, "cancel_attempt", cancel_attempt)
    monkeypatch.setattr(auth_router.auth_service, "logout", logout)
    return c


@pytest.fixture
def client():
    return TestClient(app)


def call(client, name, headers=None):
    headers = headers or {}
    if name == "login":
        return client.post(LOGIN, headers=headers)
    if name == "logout":
        return client.post(LOGOUT, headers=headers)
    return client.delete(CANCEL, headers=headers)


def performed(calls, name):
    if name == "login":
        return calls.start
    if name == "logout":
        return calls.logout
    return len(calls.cancel)


ENDPOINTS = ["login", "logout", "cancel"]


@pytest.mark.parametrize("name", ENDPOINTS)
def test_foreign_origin_is_refused_with_403(client, calls, name):
    r = call(client, name, {"Origin": FOREIGN})
    assert r.status_code == 403


@pytest.mark.parametrize("name", ENDPOINTS)
def test_foreign_origin_has_no_side_effect(client, calls, name):
    call(client, name, {"Origin": FOREIGN})
    assert performed(calls, name) == 0


@pytest.mark.parametrize("name", ENDPOINTS)
@pytest.mark.parametrize("origin", [
    "null", "http://testserver.evil.com", "http://user@testserver",
    "http://testserver/path", "ftp://testserver", ""])
def test_malformed_or_lookalike_origin_is_refused(client, calls, name, origin):
    r = call(client, name, {"Origin": origin})
    assert r.status_code == 403
    assert performed(calls, name) == 0


@pytest.mark.parametrize("name", ENDPOINTS)
def test_same_origin_is_accepted_and_performed(client, calls, name):
    r = call(client, name, {"Origin": SAME})
    assert r.status_code == 200
    assert performed(calls, name) == 1


def test_same_origin_login_returns_attempt_payload(client, calls):
    body = client.post(LOGIN, headers={"Origin": SAME}).json()
    assert body["success"] is True
    assert body["attempt_id"] == "abc123"


@pytest.mark.parametrize("name", ENDPOINTS)
def test_absent_origin_is_accepted_like_existing_guard(client, calls, name):
    r = call(client, name)
    assert r.status_code == 200
    assert performed(calls, name) == 1


@pytest.mark.parametrize("name", ENDPOINTS)
def test_origin_with_host_from_allowed_hosts_set_is_accepted(client, calls, monkeypatch, name):
    monkeypatch.setattr(
        settings_store, "ALLOWED_HOSTS",
        settings_store.parse_allowed_hosts(f"testserver,{EXTRA_HOST}"))
    r = call(client, name, {"Origin": f"https://{EXTRA_HOST}"})
    assert r.status_code == 200
    assert performed(calls, name) == 1


@pytest.mark.parametrize("name", ENDPOINTS)
def test_origin_host_outside_allowed_set_is_refused(client, calls, monkeypatch, name):
    monkeypatch.setattr(
        settings_store, "ALLOWED_HOSTS", settings_store.parse_allowed_hosts("testserver"))
    r = call(client, name, {"Origin": f"https://{EXTRA_HOST}"})
    assert r.status_code == 403
    assert performed(calls, name) == 0


def test_foreign_origin_login_does_not_consume_single_attempt_slot(client, calls):
    refused = client.post(LOGIN, headers={"Origin": FOREIGN})
    assert refused.status_code == 403
    assert calls.slot_taken is False
    legit = client.post(LOGIN, headers={"Origin": SAME})
    assert legit.status_code == 200
    assert legit.json()["success"] is True
    assert calls.start == 1


def test_repeated_foreign_origin_logins_never_cause_409_for_the_legit_user(client, calls):
    for _ in range(3):
        assert client.post(LOGIN, headers={"Origin": FOREIGN}).status_code == 403
    assert client.post(LOGIN, headers={"Origin": SAME}).status_code == 200


def test_second_legit_login_still_gets_409_when_slot_taken(client, calls):
    assert client.post(LOGIN, headers={"Origin": SAME}).status_code == 200
    assert client.post(LOGIN, headers={"Origin": SAME}).status_code == 409


def test_auth_status_get_is_not_blocked_by_foreign_origin(client, monkeypatch):
    class S:
        is_authenticated = False
        subscription_status = None
        subscribed_product = None
        expires_at = None
        expires_in_hours = None
        expires_in_days = None
        expiring_soon = False
        error = None

    monkeypatch.setattr(auth_router.auth_service, "get_auth_status", lambda: S(), raising=False)
    r = client.get(STATUS, headers={"Origin": FOREIGN})
    assert r.status_code != 403


def test_browser_login_status_get_is_not_blocked_by_foreign_origin(client, monkeypatch):
    monkeypatch.setattr(gui_login, "get_status", lambda attempt_id: None)
    r = client.get(LOGIN_STATUS, headers={"Origin": FOREIGN})
    assert r.status_code == 200
    assert r.json()["status"] == "not_found"
