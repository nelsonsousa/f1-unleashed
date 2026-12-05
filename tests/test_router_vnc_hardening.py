import asyncio
import re
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app.routers.auth as auth_router
from app.services import gui_login
from tests.unit.vnc_harness import rig

SECRET = "S" * 43

app = FastAPI()
app.include_router(auth_router.router, prefix="/api/v1/auth")


class FakeUpstream:
    def __init__(self, end_immediately=False):
        self.sent = []
        self.end_immediately = end_immediately
        self._closed = None

    async def __aenter__(self):
        self._closed = asyncio.Event()
        return self

    async def __aexit__(self, *exc):
        return False

    async def send(self, data):
        self.sent.append(data)

    async def close(self):
        self._closed.set()

    def __aiter__(self):
        return self._messages()

    async def _messages(self):
        if not self.end_immediately:
            await self._closed.wait()
        return
        yield


class FakeConnect:
    def __init__(self):
        self.calls = []
        self.upstreams = []
        self.oserror = False
        self.end_immediately = False

    def __call__(self, uri, subprotocols=None, **kwargs):
        self.calls.append((uri, subprotocols))
        if self.oserror:
            raise OSError("refused")
        upstream = FakeUpstream(self.end_immediately)
        self.upstreams.append(upstream)
        return upstream


@pytest.fixture
def connect(monkeypatch):
    fake = FakeConnect()
    monkeypatch.setattr(auth_router.websockets, "connect", fake)
    return fake


@pytest.fixture
def live_attempt(rig):
    gui_login._attempts["abc123"] = gui_login.LoginAttempt(
        attempt_id="abc123", status="running", ws_port=43210, ws_token=SECRET)
    return "abc123"


@pytest.fixture
def client():
    return TestClient(app)


URL = "/api/v1/auth/vnc/{}/websockify"


def test_ac4_upstream_uri_is_loopback_with_port_and_token(connect, live_attempt, client):
    with client.websocket_connect(URL.format(live_attempt)):
        pass
    assert len(connect.calls) == 1
    assert connect.calls[0][0] == f"ws://127.0.0.1:43210/websockify?token={SECRET}"


def test_ac4_upstream_uri_never_uses_localhost_or_another_port(connect, live_attempt, client):
    with client.websocket_connect(URL.format(live_attempt)):
        pass
    uri = connect.calls[0][0]
    assert "localhost" not in uri
    assert re.fullmatch(r"ws://127\.0\.0\.1:43210/websockify\?token=[A-Za-z0-9_-]+", uri)


def test_ac4_each_attempt_uses_its_own_port_and_secret(connect, rig, client):
    gui_login._attempts["a"] = gui_login.LoginAttempt(
        attempt_id="a", status="running", ws_port=4001, ws_token="a" * 43)
    with client.websocket_connect(URL.format("a")):
        pass
    gui_login.release_viewer("a")
    gui_login._attempts["a"].ws_port = 4002
    gui_login._attempts["a"].ws_token = "b" * 43
    with client.websocket_connect(URL.format("a")):
        pass
    assert [c[0] for c in connect.calls] == [
        f"ws://127.0.0.1:4001/websockify?token={'a' * 43}",
        f"ws://127.0.0.1:4002/websockify?token={'b' * 43}",
    ]


def test_ac18_second_viewer_is_closed_with_4009_and_opens_no_upstream(
        connect, live_attempt, client):
    with client.websocket_connect(URL.format(live_attempt)) as first:
        with pytest.raises(WebSocketDisconnect) as info:
            with client.websocket_connect(URL.format(live_attempt)):
                pass
        assert info.value.code == 4009
        assert len(connect.calls) == 1
        first.send_bytes(b"still-alive")
    assert connect.upstreams[0].sent == [b"still-alive"]


def test_ac18_third_viewer_also_refused_while_first_connected(connect, live_attempt, client):
    with client.websocket_connect(URL.format(live_attempt)):
        for _ in range(2):
            with pytest.raises(WebSocketDisconnect) as info:
                with client.websocket_connect(URL.format(live_attempt)):
                    pass
            assert info.value.code == 4009
    assert len(connect.calls) == 1


def test_ac19_slot_freed_after_client_disconnect(connect, live_attempt, client):
    with client.websocket_connect(URL.format(live_attempt)):
        pass
    with client.websocket_connect(URL.format(live_attempt)):
        pass
    assert len(connect.calls) == 2


def test_ac19_slot_freed_after_upstream_closes(connect, live_attempt, client):
    connect.end_immediately = True
    with client.websocket_connect(URL.format(live_attempt)) as ws:
        with pytest.raises(WebSocketDisconnect):
            ws.receive_bytes()
    claim = gui_login.claim_viewer(live_attempt)
    assert claim is not None


def test_ac19_slot_freed_after_upstream_connect_failure(connect, live_attempt, client):
    connect.oserror = True
    with client.websocket_connect(URL.format(live_attempt)) as ws:
        with pytest.raises(WebSocketDisconnect) as info:
            ws.receive_bytes()
    assert info.value.code == 1011
    connect.oserror = False
    with client.websocket_connect(URL.format(live_attempt)):
        pass
    assert len(connect.calls) == 2


def test_ac20_unknown_attempt_closes_with_4004(connect, rig, client):
    with pytest.raises(WebSocketDisconnect) as info:
        with client.websocket_connect(URL.format("nope")):
            pass
    assert info.value.code == 4004
    assert connect.calls == []


@pytest.mark.parametrize("status", ["success", "failed", "error", "expired"])
def test_ac20_finished_attempt_closes_with_4004(connect, rig, client, status):
    gui_login._attempts["old"] = gui_login.LoginAttempt(
        attempt_id="old", status=status, ws_port=4242, ws_token=SECRET)
    with pytest.raises(WebSocketDisconnect) as info:
        with client.websocket_connect(URL.format("old")):
            pass
    assert info.value.code == 4004
    assert connect.calls == []


def test_ac20_4004_does_not_take_the_viewer_slot(connect, rig, client):
    gui_login._attempts["old"] = gui_login.LoginAttempt(
        attempt_id="old", status="success", ws_port=4242, ws_token=SECRET)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(URL.format("old")):
            pass
    assert gui_login._attempts["old"].viewer_connected is False


def test_ac10_second_start_returns_409_with_error_body(rig, client):
    gui_login._attempts["held"] = gui_login.LoginAttempt(attempt_id="held", status="running")
    r = client.post("/api/v1/auth/browser-login")
    assert r.status_code == 409
    body = r.json()
    assert body["success"] is False
    assert body["attempt_id"] is None
    assert body["novnc_url"] is None
    assert isinstance(body["error"], str) and body["error"].strip()
    assert rig.spawned == []


def test_ac10_409_while_attempt_is_starting(rig, client):
    gui_login._attempts["held"] = gui_login.LoginAttempt(attempt_id="held", status="starting")
    assert client.post("/api/v1/auth/browser-login").status_code == 409


def test_ac10_409_body_has_exactly_the_documented_keys(rig, client):
    gui_login._attempts["held"] = gui_login.LoginAttempt(attempt_id="held", status="running")
    body = client.post("/api/v1/auth/browser-login").json()
    assert set(body) == {"success", "attempt_id", "novnc_url", "error"}


def test_ac10_other_start_failure_keeps_200_and_success_false(client):
    with mock.patch.object(gui_login, "start_attempt",
                           mock.AsyncMock(side_effect=RuntimeError("Xvfb did not start"))):
        r = client.post("/api/v1/auth/browser-login")
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is False
    assert body["error"] == "Xvfb did not start"


def test_ac10_successful_start_returns_200_with_same_shape(client):
    result = {"attempt_id": "abc", "vnc_path_prefix": "/api/v1/auth/vnc/abc"}
    with mock.patch.object(gui_login, "start_attempt", mock.AsyncMock(return_value=result)):
        r = client.post("/api/v1/auth/browser-login")
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["attempt_id"] == "abc"
    assert body["novnc_url"].startswith("/api/v1/auth/vnc/abc/vnc.html")
    assert "path=websockify" in body["novnc_url"]
    assert body["error"] is None


def test_ac10_finished_attempt_does_not_cause_409(rig, client):
    gui_login._attempts["old"] = gui_login.LoginAttempt(attempt_id="old", status="expired")
    with mock.patch.object(gui_login, "start_attempt",
                           mock.AsyncMock(return_value={"attempt_id": "n",
                                                        "vnc_path_prefix": "/p"})) as m:
        r = client.post("/api/v1/auth/browser-login")
    assert r.status_code == 200
    m.assert_awaited_once()


def test_ac3_secret_absent_from_post_and_status_responses(rig, client):
    async def go():
        result = await gui_login.start_attempt()
        return result, rig.secret(result["attempt_id"])

    result, secret = rig.run(go)
    with mock.patch.object(gui_login, "start_attempt", mock.AsyncMock(return_value=result)):
        post = client.post("/api/v1/auth/browser-login")
    assert post.status_code == 200
    assert secret not in post.text
    gui_login._attempts[result["attempt_id"]] = gui_login.LoginAttempt(
        attempt_id=result["attempt_id"], status="running", ws_token=secret)
    status = client.get(f"/api/v1/auth/browser-login/{result['attempt_id']}/status")
    assert status.status_code == 200
    assert secret not in status.text
