"""1008 websocket origin."""
import asyncio
import logging
from unittest import mock

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketDenialResponse
from starlette.websockets import WebSocketDisconnect

from app import settings as settings_store
from app.main import app
import app.main as main_module
import app.routers.auth as auth_router
import app.routers.livetiming_stream as stream_router

LIVE = "/api/v1/livetiming/ws/x"
VNC_KNOWN = "/api/v1/auth/vnc/known-attempt/websockify"
VNC_UNKNOWN = "/api/v1/auth/vnc/no-such-attempt/websockify"

FOREIGN_ORIGINS = [
    "https://evil.example",
    "http://evil.example",
    "null",
    "https://localhost.evil.example",
    "http://localhost.evil.example:1950",
    "http://user@localhost:1950",
    "http://user:pw@127.0.0.1:1950",
    "http://localhost:1950/x",
    "http://localhost:1950?x=1",
    "http://localhost:1950#f",
    "file://",
    "file:///etc/passwd",
    "chrome-extension://abcdef",
    "ftp://localhost",
    "ws://localhost:1950",
    "localhost:1950",
    "",
]

ALLOWED_ORIGINS = [
    "http://localhost:1950",
    "http://127.0.0.1:1950",
    "http://localhost:1951",
    "http://127.0.0.1:1988",
    "http://localhost",
    "https://localhost",
    "http://LOCALHOST:1950",
]


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def engine():
    fake = mock.MagicMock()
    fake.add_client = mock.AsyncMock(return_value=1)
    fake.handle_command = mock.AsyncMock()
    with mock.patch.object(stream_router.session_manager, "get_or_create",
                           mock.AsyncMock(return_value=fake)) as get_or_create:
        fake.get_or_create = get_or_create
        yield fake


@pytest.fixture
def vnc():
    def port(attempt_id):
        return 59999 if attempt_id == "known-attempt" else None

    def claim(attempt_id):
        return (59999, "token") if attempt_id == "known-attempt" else None

    with mock.patch.object(auth_router.gui_login, "get_ws_port", side_effect=port) as lookup, \
            mock.patch.object(auth_router.gui_login, "claim_viewer", side_effect=claim), \
            mock.patch.object(auth_router.gui_login, "release_viewer"), \
            mock.patch.object(auth_router.websockets, "connect",
                              side_effect=OSError("no upstream in unit test")) as upstream:
        yield mock.Mock(lookup=lookup, upstream=upstream)


@pytest.fixture
def refused_hosts():
    def _clear_all():
        main_module._refused_hosts.clear()
        for name in dir(main_module):
            if name.startswith("_refused_"):
                value = getattr(main_module, name)
                if hasattr(value, "clear"):
                    value.clear()

    _clear_all()
    yield
    _clear_all()


def hdrs(origin, host="localhost"):
    h = {"host": host}
    if origin is not None:
        h["origin"] = origin
    return h


def assert_denied_403(client, path, headers):
    with pytest.raises(WebSocketDenialResponse) as exc:
        with client.websocket_connect(path, headers=headers):
            pass
    assert exc.value.status_code == 403
    return exc.value


def raw_ws(path, headers, extensions):
    sent = []
    queue = [{"type": "websocket.connect"}]

    async def receive():
        if queue:
            return queue.pop(0)
        return {"type": "websocket.disconnect", "code": 1005}

    async def send(message):
        sent.append(message)

    scope = {"type": "websocket", "asgi": {"version": "3.0"}, "http_version": "1.1",
             "scheme": "ws", "path": path, "raw_path": path.encode(), "query_string": b"",
             "root_path": "", "headers": headers, "client": ("127.0.0.1", 50000),
             "server": ("localhost", 1950), "subprotocols": [], "extensions": extensions}
    asyncio.run(app(scope, receive, send))
    return sent



@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_defect_livetiming_foreign_origin_is_refused_with_403(client, engine, origin):
    assert_denied_403(client, LIVE, hdrs(origin))
    engine.get_or_create.assert_not_called()


def test_defect_livetiming_foreign_origin_with_loopback_ip_host_is_refused(client, engine):
    assert_denied_403(client, LIVE, hdrs("http://evil.example", host="127.0.0.1:1950"))
    engine.get_or_create.assert_not_called()


def test_defect_livetiming_foreign_origin_with_port_in_host_is_refused(client, engine):
    assert_denied_403(client, LIVE, hdrs("https://evil.example", host="localhost:1950"))
    engine.get_or_create.assert_not_called()



@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
@pytest.mark.parametrize("path", [VNC_KNOWN, VNC_UNKNOWN])
def test_defect_vnc_foreign_origin_is_refused_with_403(client, vnc, path, origin):
    assert_denied_403(client, path, hdrs(origin))
    vnc.lookup.assert_not_called()
    vnc.upstream.assert_not_called()


def test_defect_vnc_origin_check_precedes_attempt_lookup(client, vnc):
    err = assert_denied_403(client, VNC_UNKNOWN, hdrs("https://evil.example"))
    assert err.status_code == 403
    vnc.lookup.assert_not_called()


def test_defect_vnc_foreign_origin_with_loopback_ip_host_is_refused(client, vnc):
    assert_denied_403(client, VNC_KNOWN, hdrs("http://evil.example", host="127.0.0.1:1950"))
    vnc.lookup.assert_not_called()



@pytest.mark.parametrize("origin", ALLOWED_ORIGINS)
def test_guard_livetiming_allowed_origin_reaches_the_handler(client, engine, origin):
    with client.websocket_connect(LIVE, headers=hdrs(origin)) as ws:
        ws.close()
    engine.get_or_create.assert_called_once()


@pytest.mark.parametrize("origin", ALLOWED_ORIGINS)
def test_guard_vnc_allowed_origin_known_attempt_is_accepted(client, vnc, origin):
    with client.websocket_connect(VNC_KNOWN, headers=hdrs(origin)) as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert exc.value.code == 1011
    vnc.lookup.assert_called_once_with("known-attempt")


@pytest.mark.parametrize("origin", ALLOWED_ORIGINS)
def test_guard_vnc_allowed_origin_unknown_attempt_gets_4004_from_handler(client, vnc, origin):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(VNC_UNKNOWN, headers=hdrs(origin)):
            pass
    assert getattr(exc.value, "code", None) == 4004
    vnc.lookup.assert_called_once_with("no-such-attempt")


def test_guard_vnc_unknown_attempt_reason_is_attempt_not_found_not_origin(client, vnc):
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(VNC_UNKNOWN, headers=hdrs("http://localhost:1950")):
            pass
    vnc.lookup.assert_called_once()
    assert getattr(exc.value, "code", None) == 4004


def test_guard_deployed_host_origin_accepted_when_host_is_configured(client, engine, vnc):
    allowed = frozenset(settings_store.ALLOWED_HOSTS | {"f1.example.com"})
    with mock.patch.object(settings_store, "ALLOWED_HOSTS", allowed):
        with client.websocket_connect(LIVE, headers=hdrs("https://f1.example.com",
                                                          host="f1.example.com")) as ws:
            ws.close()
        engine.get_or_create.assert_called_once()
        with client.websocket_connect(VNC_KNOWN, headers=hdrs("https://f1.example.com",
                                                               host="f1.example.com")) as ws:
            with pytest.raises(WebSocketDisconnect):
                ws.receive_text()
        vnc.lookup.assert_called_once()


def test_defect_deployed_host_is_not_allowed_as_origin_when_not_configured(client, engine):
    assert_denied_403(client, LIVE, hdrs("https://f1.example.com"))
    engine.get_or_create.assert_not_called()


def test_defect_configured_host_origin_does_not_open_other_origins(client, engine):
    allowed = frozenset(settings_store.ALLOWED_HOSTS | {"f1.example.com"})
    with mock.patch.object(settings_store, "ALLOWED_HOSTS", allowed):
        assert_denied_403(client, LIVE, hdrs("https://evil.example"))
    engine.get_or_create.assert_not_called()



def test_guard_livetiming_without_origin_is_accepted(client, engine):
    with client.websocket_connect(LIVE, headers=hdrs(None)) as ws:
        ws.close()
    engine.get_or_create.assert_called_once()


def test_guard_vnc_without_origin_known_attempt_is_accepted(client, vnc):
    with client.websocket_connect(VNC_KNOWN, headers=hdrs(None)) as ws:
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_text()
    assert exc.value.code == 1011
    vnc.lookup.assert_called_once()


def test_guard_vnc_without_origin_unknown_attempt_reaches_lookup(client, vnc):
    with pytest.raises((WebSocketDisconnect, WebSocketDenialResponse)):
        with client.websocket_connect(VNC_UNKNOWN, headers=hdrs(None)):
            pass
    vnc.lookup.assert_called_once_with("no-such-attempt")


def test_defect_empty_origin_header_is_refused_on_both_routes(client, engine, vnc):
    assert_denied_403(client, LIVE, hdrs(""))
    assert_denied_403(client, VNC_KNOWN, hdrs(""))
    engine.get_or_create.assert_not_called()
    vnc.lookup.assert_not_called()



OWN_B = b"http://localhost:1950"
EVIL_B = b"https://evil.example"
REPEATED = [[OWN_B, EVIL_B], [EVIL_B, OWN_B], [OWN_B, OWN_B]]


@pytest.mark.parametrize("origins", REPEATED)
@pytest.mark.parametrize("path", [LIVE, VNC_KNOWN])
def test_defect_websocket_with_repeated_origin_is_refused(engine, vnc, path, origins):
    sent = raw_ws(path, [(b"host", b"localhost")] + [(b"origin", o) for o in origins], {})
    assert [m["type"] for m in sent] == ["websocket.close"], sent
    assert sent[0]["code"] == 1008
    engine.get_or_create.assert_not_called()
    vnc.lookup.assert_not_called()


@pytest.mark.parametrize("origins", REPEATED)
def test_defect_write_with_repeated_origin_is_403(client, origins):
    r = client.post("/api/v1/route-added-later",
                    headers=[("host", "localhost")] + [("origin", o.decode()) for o in origins])
    assert r.status_code == 403



@pytest.mark.parametrize("origin", ["http://localhost:1950", "https://evil.example", None])
@pytest.mark.parametrize("path", [LIVE, VNC_KNOWN])
def test_guard_foreign_host_is_400_whatever_the_origin(client, engine, vnc, path, origin):
    err = None
    with pytest.raises(WebSocketDenialResponse) as exc:
        with client.websocket_connect(path, headers=hdrs(origin, host="evil.example")):
            pass
    err = exc.value
    assert err.status_code == 400
    assert "F1UNLEASHED_ALLOWED_HOSTS" in err.text
    engine.get_or_create.assert_not_called()
    vnc.lookup.assert_not_called()



def test_defect_refusal_without_denial_extension_is_a_single_close_1008(engine):
    sent = raw_ws(LIVE, [(b"host", b"localhost"), (b"origin", b"https://evil.example")], {})
    assert [m["type"] for m in sent] == ["websocket.close"], sent
    assert sent[0]["code"] == 1008
    engine.get_or_create.assert_not_called()


def test_defect_refusal_with_denial_extension_is_403_plain_text(engine):
    sent = raw_ws(LIVE, [(b"host", b"localhost"), (b"origin", b"https://evil.example")],
                  {"websocket.http.response": {}})
    types = [m["type"] for m in sent]
    assert "websocket.accept" not in types
    assert types[0] == "websocket.http.response.start", sent
    assert sent[0]["status"] == 403
    engine.get_or_create.assert_not_called()


def test_defect_vnc_refusal_without_denial_extension_is_a_single_close_1008(vnc):
    sent = raw_ws(VNC_UNKNOWN, [(b"host", b"localhost"), (b"origin", b"https://evil.example")], {})
    assert [m["type"] for m in sent] == ["websocket.close"], sent
    assert sent[0]["code"] == 1008
    vnc.lookup.assert_not_called()


def test_defect_refusal_body_does_not_echo_the_origin(client):
    sentinel = "https://evil-sentinel-origin.example"
    err = assert_denied_403(client, LIVE, hdrs(sentinel))
    assert "sentinel" not in err.text
    assert err.text.strip() != ""


def test_defect_origin_refusal_differs_from_host_refusal(client):
    host_err = None
    with pytest.raises(WebSocketDenialResponse) as exc:
        with client.websocket_connect(LIVE, headers=hdrs("http://localhost:1950", host="evil.example")):
            pass
    host_err = exc.value
    origin_err = assert_denied_403(client, LIVE, hdrs("https://evil.example"))
    assert host_err.status_code != origin_err.status_code


def test_guard_allowed_raw_websocket_is_accepted(engine):
    sent = raw_ws(LIVE, [(b"host", b"localhost"), (b"origin", b"http://localhost:1950")], {})
    assert sent[0]["type"] == "websocket.accept", sent



@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://localhost:1950"])
def test_guard_http_get_with_any_origin_is_not_blocked(client, origin):
    r = client.get("/health", headers=hdrs(origin))
    assert r.status_code == 200


def test_guard_http_foreign_host_still_400(client):
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 400


def test_guard_lifespan_scope_passes_through():
    with TestClient(app) as c:
        assert c.get("/health", headers={"host": "localhost"}).status_code == 200



def _origin_warnings(caplog):
    return [r for r in caplog.records
            if r.levelname == "WARNING" and "origin" in r.getMessage().lower()]


def test_defect_refused_origin_is_warned_once_per_distinct_value(client, engine, refused_hosts, caplog):
    caplog.set_level(logging.WARNING)
    for _ in range(3):
        assert_denied_403(client, LIVE, hdrs("https://one-evil.example"))
    assert_denied_403(client, LIVE, hdrs("https://two-evil.example"))
    warned = _origin_warnings(caplog)
    assert len(warned) == 2, [r.getMessage() for r in warned]
    assert "one-evil.example" in warned[0].getMessage()
    assert "two-evil.example" in warned[1].getMessage()


def test_defect_refused_origin_log_line_is_sanitised_and_truncated(engine, refused_hosts, caplog):
    caplog.set_level(logging.WARNING)
    hostile = b"https://bad\x1b[31m\r\nFORGED.example" + b"x" * 300
    sent = raw_ws(LIVE, [(b"host", b"localhost"), (b"origin", hostile)], {})
    assert [m["type"] for m in sent] == ["websocket.close"]
    warned = _origin_warnings(caplog)
    assert len(warned) == 1
    line = warned[0].getMessage()
    assert not any(ord(c) < 32 or ord(c) == 127 for c in line)
    assert "x" * 101 not in line


def test_defect_refused_origin_log_memory_and_count_are_bounded(engine, refused_hosts, caplog):
    caplog.set_level(logging.WARNING)
    for i in range(100):
        raw_ws(LIVE, [(b"host", b"localhost"), (b"origin", f"https://e{i}.example".encode())], {})
    assert 1 <= len(_origin_warnings(caplog)) <= 32


def test_guard_allowed_origin_logs_no_origin_warning(client, engine, refused_hosts, caplog):
    caplog.set_level(logging.WARNING)
    with client.websocket_connect(LIVE, headers=hdrs("http://localhost:1950")) as ws:
        ws.close()
    assert _origin_warnings(caplog) == []



def _host_warnings(caplog):
    return [r for r in caplog.records
            if r.levelname == "WARNING" and "ALLOWED_HOSTS" in r.getMessage()]


def _refuse_hosts(client, prefix, count):
    for i in range(count):
        with pytest.raises(WebSocketDenialResponse) as exc:
            with client.websocket_connect(LIVE, headers={"host": f"{prefix}{i}.example"}):
                pass
        assert exc.value.status_code == 400


def _refuse_origins(client, prefix, count):
    for i in range(count):
        assert_denied_403(client, LIVE, hdrs(f"https://{prefix}{i}.example"))


def test_defect_filling_origin_cap_does_not_suppress_host_warning(client, engine, refused_hosts, caplog):
    caplog.set_level(logging.WARNING)
    _refuse_origins(client, "flood", 40)
    caplog.clear()
    _refuse_hosts(client, "rebind", 1)
    warned = _host_warnings(caplog)
    assert len(warned) == 1, [r.getMessage() for r in caplog.records]
    assert "rebind0.example" in warned[0].getMessage()


def test_defect_filling_host_cap_does_not_suppress_origin_warning(client, engine, refused_hosts, caplog):
    caplog.set_level(logging.WARNING)
    _refuse_hosts(client, "hostflood", 40)
    caplog.clear()
    _refuse_origins(client, "late", 1)
    warned = _origin_warnings(caplog)
    assert len(warned) == 1, [r.getMessage() for r in caplog.records]
    assert "late0.example" in warned[0].getMessage()


def test_guard_origin_and_host_logs_are_each_bounded_at_cap(client, engine, refused_hosts, caplog):
    caplog.set_level(logging.WARNING)
    _refuse_origins(client, "o", 80)
    _refuse_hosts(client, "h", 80)
    assert 1 <= len(_origin_warnings(caplog)) <= 32
    assert 1 <= len(_host_warnings(caplog)) <= 32
    total = sum(len(getattr(main_module, n)) for n in dir(main_module)
                if n.startswith("_refused_") and hasattr(getattr(main_module, n), "__len__")
                and not isinstance(getattr(main_module, n), str))
    assert total <= 64
