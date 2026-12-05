"""951 host cors bind."""
import json
import os
import shutil
import subprocess
import sys
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app import settings as settings_store
from app.main import app
from tests._settings_hardening_support import REPO_ROOT, URL, Store

ENV_VAR = "F1UNLEASHED_ALLOWED_HOSTS"


@pytest.fixture
def store(tmp_path, monkeypatch):
    return Store(tmp_path, monkeypatch)


@pytest.fixture
def client():
    return TestClient(app)


def run_probe(cases, env_value=None):
    env = {k: v for k, v in os.environ.items() if k != ENV_VAR}
    env["PYTHONPATH"] = str(REPO_ROOT)
    if env_value is not None:
        env[ENV_VAR] = env_value
    out = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tests" / "_host_probe.py"), json.dumps(cases)],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=600)
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("PROBE:")]
    assert line, f"probe produced no result: rc={out.returncode} stderr={out.stderr[-800:]}"
    return json.loads(line[-1][len("PROBE:"):])


def get(host, path="/health", origin=None, method="GET", body=None):
    headers = {"host": host}
    if origin is not None:
        headers["origin"] = origin
    case = {"method": method, "path": path, "headers": headers}
    if body is not None:
        case["json"] = body
    return case


DEFAULT_ALLOWED = ["localhost", "LOCALHOST", "localhost:1950", "127.0.0.1", "127.0.0.1:1988",
                   "localhost:1951", "localhost:1984", "localhost:1990", "localhost:1991",
                   "127.0.0.1:1950"]
DEFAULT_REFUSED = ["[::1]:1950", "[::1]", "testserver", "0.0.0.0:1950", "127.1", "localhost.",
                   "evil.example", "192.168.1.20:1950", "localhost.evil.example",
                   "2130706433"]


@pytest.fixture(scope="module")
def default_probe():
    cases = [get(h) for h in DEFAULT_ALLOWED] + [get(h) for h in DEFAULT_REFUSED]
    cases += [
        get("localhost:1950", "/api/v1/settings", origin="http://localhost:1951"),
        get("localhost:1950", "/api/v1/settings", origin="http://127.0.0.1:1988"),
        get("localhost:1950", "/api/v1/settings", origin="https://f1.example.com"),
        get("localhost:1950", "/api/v1/settings", origin="https://evil.example"),
        get("localhost:1950", "/api/v1/settings", origin="null"),
        get("localhost:1950", "/api/v1/settings"),
    ]
    results = run_probe(cases)
    n, m = len(DEFAULT_ALLOWED), len(DEFAULT_REFUSED)
    return {
        "allowed": dict(zip(DEFAULT_ALLOWED, results[:n])),
        "refused": dict(zip(DEFAULT_REFUSED, results[n:n + m])),
        "cors": results[n + m:],
    }



def test_default_allowlist_accepts_localhost_and_loopback_on_any_port(default_probe):
    bad = {h: r["status"] for h, r in default_probe["allowed"].items() if r["status"] != 200}
    assert not bad, bad


def test_default_allowlist_refuses_everything_else_including_testserver(default_probe):
    bad = {h: r["status"] for h, r in default_probe["refused"].items() if r["status"] != 400}
    assert not bad, bad



def test_default_cors_echoes_own_origins_never_a_wildcard(default_probe):
    own1, own2, deployed, evil, null, none = default_probe["cors"]
    assert own1["acao"] == "http://localhost:1951"
    assert own2["acao"] == "http://127.0.0.1:1988"
    assert deployed["acao"] is None
    assert evil["acao"] is None
    assert null["acao"] is None
    assert none["acao"] is None



def test_configured_hosts_extend_the_defaults_and_nothing_else(tmp_path):
    cases = [
        get("192.168.1.20:1951"), get("f1.example.com"), get("F1.EXAMPLE.COM:443"),
        get("localhost:1950"), get("127.0.0.1"),
        get("other.example"), get("anything.example"), get("evil.example:1950"),
        get("testserver"),
        get("localhost:1950", "/api/v1/settings", origin="https://f1.example.com"),
        get("localhost:1950", "/api/v1/settings", origin="http://192.168.1.20:1951"),
        get("localhost:1950", "/api/v1/settings", origin="https://evil.example"),
        get("f1.example.com", "/api/v1/settings", origin="https://f1.example.com",
            method="PUT", body={"debug": True}),
        get("f1.example.com", "/api/v1/settings", origin="https://evil.example",
            method="PUT", body={"debug": True}),
    ]
    results = run_probe(cases, env_value=" 192.168.1.20 , F1.Example.com:8443,*,")
    status = [r["status"] for r in results]
    assert status[:5] == [200, 200, 200, 200, 200]
    assert status[5:9] == [400, 400, 400, 400]
    assert results[9]["acao"] == "https://f1.example.com"
    assert results[10]["acao"] == "http://192.168.1.20:1951"
    assert results[11]["acao"] is None
    assert status[12] == 200
    assert status[13] == 403


def test_instance_env_file_channel_extends_defaults(tmp_path, monkeypatch):
    inst = tmp_path / "instance.env"
    inst.write_text(f"PORT=1951\n{ENV_VAR}=10.1.2.3\n")
    monkeypatch.delenv(ENV_VAR, raising=False)
    monkeypatch.setattr(settings_store, "_INSTANCE_FILE", inst)
    hosts = settings_store.load_allowed_hosts()
    assert {"localhost", "127.0.0.1", "10.1.2.3"} <= set(hosts)


def test_env_value_is_parsed_case_insensitively_and_drops_invalid_entries(monkeypatch):
    monkeypatch.setenv(ENV_VAR, " 192.168.1.20 , F1.Example.com:8443,*,*.example.com,a b,")
    hosts = set(settings_store.load_allowed_hosts())
    assert hosts == {"localhost", "127.0.0.1", "192.168.1.20", "f1.example.com"}


def test_no_production_default_contains_testserver():
    assert "testserver" not in settings_store.DEFAULT_ALLOWED_HOSTS
    assert "testserver" not in settings_store.parse_allowed_hosts(None)



EVIL_HOSTS = ["evil.example", "evil.example:1950"]


@pytest.mark.parametrize("host", EVIL_HOSTS)
@pytest.mark.parametrize("path", ["/health", "/", "/static/js/settings.js", "/api/v1/settings"])
def test_foreign_host_is_400_on_every_route(client, store, host, path):
    r = client.get(path, headers={"host": host})
    assert r.status_code == 400, (path, r.status_code)


@pytest.mark.parametrize("host", EVIL_HOSTS)
def test_foreign_host_never_reaches_the_handler(client, store, host):
    with mock.patch.object(settings_store, "load") as load:
        r = client.get(URL, headers={"host": host})
    assert r.status_code == 400
    load.assert_not_called()
    with mock.patch.object(settings_store, "save") as save:
        r = client.put(URL, json={"debug": True}, headers={"host": host})
    assert r.status_code == 400
    save.assert_not_called()


def test_foreign_host_response_does_not_echo_the_host(client, store):
    r = client.get("/health", headers={"host": "evil-sentinel-host.example"})
    assert r.status_code == 400
    assert "evil-sentinel-host" not in r.text


ALLOWED_HOSTS_VAR = "F1UNLEASHED_ALLOWED_HOSTS"


@pytest.fixture
def refused_hosts():
    import app.main as main_module
    main_module._refused_hosts.clear()
    yield main_module._refused_hosts
    main_module._refused_hosts.clear()


def _host_warnings(caplog):
    return [r for r in caplog.records
            if r.levelname == "WARNING" and ALLOWED_HOSTS_VAR in r.getMessage()]


def test_refused_host_body_names_the_variable_and_not_the_host(client, store):
    fake = "-".join(["evil", "sentinel", "host"]) + ".example"
    r = client.get("/health", headers={"host": fake})
    assert r.status_code == 400
    assert ALLOWED_HOSTS_VAR in r.text
    assert "sentinel" not in r.text
    assert fake not in r.text


def test_refused_host_websocket_denial_body_names_the_variable(client):
    from starlette.testclient import WebSocketDenialResponse
    with pytest.raises(WebSocketDenialResponse) as exc:
        with client.websocket_connect("/api/v1/livetiming/ws/x", headers={"host": "evil.example"}):
            pass
    assert exc.value.status_code == 400
    assert ALLOWED_HOSTS_VAR in exc.value.text


def test_refused_host_is_warned_once_per_distinct_host(client, store, refused_hosts, caplog):
    import logging
    caplog.set_level(logging.WARNING)
    for _ in range(3):
        client.get("/health", headers={"host": "one.example"})
    client.get("/health", headers={"host": "two.example"})
    warned = _host_warnings(caplog)
    assert len(warned) == 2, [r.getMessage() for r in warned]
    assert "one.example" in warned[0].getMessage()
    assert "two.example" in warned[1].getMessage()


def test_refused_host_log_line_is_sanitised_and_truncated(refused_hosts, caplog):
    import logging
    caplog.set_level(logging.WARNING)
    hostile = b"bad\x1b[31m\r\nFORGED.example" + b"x" * 300
    sent = _raw_asgi("http", [(b"host", hostile)])
    assert [m for m in sent if m["type"] == "http.response.start"][0]["status"] == 400
    warned = _host_warnings(caplog)
    assert len(warned) == 1
    line = warned[0].getMessage()
    assert not any(ord(c) < 32 or ord(c) == 127 for c in line)
    assert line.count("x") <= 100
    assert "x" * 101 not in line


def test_refused_host_memory_is_bounded(refused_hosts, caplog):
    import logging
    caplog.set_level(logging.WARNING)
    for i in range(100):
        _raw_asgi("http", [(b"host", f"h{i}.example".encode())])
    assert len(refused_hosts) <= 32
    assert len(_host_warnings(caplog)) <= 32


def test_foreign_host_websocket_is_denied_with_400(client):
    from starlette.testclient import WebSocketDenialResponse
    with pytest.raises(WebSocketDenialResponse) as exc:
        with client.websocket_connect("/api/v1/livetiming/ws/x", headers={"host": "evil.example"}):
            pass
    assert exc.value.status_code == 400


def _raw_asgi(scope_type, headers):
    import asyncio
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {"type": scope_type, "http_version": "1.1", "method": "GET", "path": "/health",
             "raw_path": b"/health", "query_string": b"", "root_path": "", "scheme": "http",
             "headers": headers, "client": ("127.0.0.1", 50000), "server": ("localhost", 1950),
             "extensions": {}}
    asyncio.run(app(scope, receive, send))
    return sent


@pytest.mark.parametrize("headers", [[], [(b"accept", b"*/*")], [(b"host", b"")]])
def test_request_without_a_usable_host_header_is_400(headers):
    sent = _raw_asgi("http", headers)
    start = [m for m in sent if m["type"] == "http.response.start"]
    assert start and start[0]["status"] == 400, sent


def test_raw_request_with_an_allowed_host_header_is_served():
    sent = _raw_asgi("http", [(b"host", b"testserver")])
    start = [m for m in sent if m["type"] == "http.response.start"]
    assert start and start[0]["status"] == 200, sent


def test_known_host_still_works_in_process(client, store):
    assert client.get("/health", headers={"host": "localhost:1950"}).status_code == 200
    assert client.get(URL, headers={"host": "127.0.0.1:1988"}).status_code == 200



def test_stored_file_cannot_widen_the_allowlist(client, store):
    store.write({"allowedHosts": ["evil.example"], ENV_VAR: "evil.example",
                 "server": {"allowedHosts": ["evil.example"]}})
    assert client.get("/health", headers={"host": "evil.example"}).status_code == 400
    assert client.get(URL, headers={"host": "evil.example"}).status_code == 400


def test_allowlist_is_not_writable_through_put(client, store):
    before = store.snapshot()
    r = client.put(URL, json={"allowedHosts": ["evil.example"]})
    assert r.status_code == 400, r.text
    assert "allowedHosts" in r.json()["detail"]
    r = client.put(URL, json={ENV_VAR: "evil.example"})
    assert r.status_code == 400, r.text
    assert store.snapshot() == before


def test_configured_hosts_are_not_in_the_get_output(client, store):
    with mock.patch.object(settings_store, "ALLOWED_HOSTS",
                           frozenset({"localhost", "127.0.0.1", "testserver", "lan-sentinel.example"}),
                           create=True):
        r = client.get(URL)
    assert r.status_code == 200
    assert "lan-sentinel" not in r.text
    assert "llowedHosts" not in r.text and "ALLOWED_HOSTS" not in r.text



@pytest.mark.parametrize("origin", ["https://evil.example", "null", "https://localhost.evil.example"])
def test_foreign_origin_gets_no_cors_header_on_get_and_preflight(client, store, origin):
    r = client.get(URL, headers={"origin": origin})
    assert "access-control-allow-origin" not in r.headers, r.headers
    r = client.options(URL, headers={"origin": origin, "access-control-request-method": "GET"})
    assert "access-control-allow-origin" not in r.headers, r.headers


@pytest.mark.parametrize("origin", ["http://localhost:1951", "http://127.0.0.1:1988"])
def test_own_origin_is_echoed_not_wildcarded(client, store, origin):
    r = client.get(URL, headers={"origin": origin})
    assert r.headers.get("access-control-allow-origin") == origin
    assert "origin" in r.headers.get("vary", "").lower()
    r = client.options(URL, headers={"origin": origin, "access-control-request-method": "GET"})
    assert r.headers.get("access-control-allow-origin") == origin


def test_requests_without_origin_are_unchanged(client, store):
    r = client.get(URL)
    assert r.status_code == 200
    assert "access-control-allow-origin" not in r.headers


def test_cors_methods_stay_get_only_and_no_credentials(client, store):
    r = client.options(URL, headers={"origin": "http://localhost:1951",
                                     "access-control-request-method": "PUT"})
    assert r.status_code == 400
    r = client.get(URL, headers={"origin": "http://localhost:1951"})
    assert "access-control-allow-credentials" not in r.headers



HARNESS = 'trap \'printf %s "$HOST" > host.out\' EXIT; . ./f1unleashed.sh __probe__ >/dev/null 2>&1'


def resolve_host(tmp_path, *, env_host=None, instance_env=None):
    shutil.copy(REPO_ROOT / "f1unleashed.sh", tmp_path / "f1unleashed.sh")
    if instance_env is not None:
        (tmp_path / "instance.env").write_text(instance_env)
    env = {k: v for k, v in os.environ.items() if k != "HOST"}
    if env_host is not None:
        env["HOST"] = env_host
    subprocess.run(["bash", "-c", HARNESS], cwd=tmp_path, env=env, timeout=60)
    return (tmp_path / "host.out").read_text()


def test_default_bind_host_is_loopback(tmp_path):
    assert resolve_host(tmp_path) == "127.0.0.1"


def test_default_bind_host_with_an_instance_env_that_does_not_set_it(tmp_path):
    assert resolve_host(tmp_path, instance_env="PORT=1951\n") == "127.0.0.1"


def test_host_env_var_overrides_the_default(tmp_path):
    assert resolve_host(tmp_path, env_host="0.0.0.0") == "0.0.0.0"


def test_instance_env_host_overrides_the_default(tmp_path):
    assert resolve_host(tmp_path, instance_env="PORT=1951\nHOST=10.0.0.5\n") == "10.0.0.5"


def test_listening_lines_report_the_effective_host():
    text = (REPO_ROOT / "f1unleashed.sh").read_text()
    assert text.count("Listening on http://$HOST:$PORT") == 2



def test_container_bind_defaults_are_unchanged():
    assert "${HOST:-0.0.0.0}" in (REPO_ROOT / "docker-entrypoint.sh").read_text()
    assert "ENV HOST=0.0.0.0" in (REPO_ROOT / "Dockerfile").read_text()
