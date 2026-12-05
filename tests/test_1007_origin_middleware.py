import re
from unittest import mock

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.responses import PlainTextResponse
from starlette.testclient import WebSocketDenialResponse

from app.main import app

FOREIGN = "https://evil.example"
OWN = "http://localhost:1950"
SAFE = {"GET", "HEAD", "OPTIONS"}

NAMED = [
    ("POST", "/api/v1/livetiming/open-cache-folder"),
    ("POST", "/api/v1/livetiming/fetch"),
    ("DELETE", "/api/v1/livetiming/cached/2026/x/y"),
    ("POST", "/api/v1/auth/browser-login"),
    ("DELETE", "/api/v1/auth/browser-login/abc"),
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/tracks/2026/x/calibration"),
    ("POST", "/api/v1/tracks/2026/x/build"),
    ("POST", "/api/v1/telemetry/audio-timeline?session=x"),
]

EVERY_WRITE_ROUTE = sorted(
    (method, re.sub(r"\{[^}]+\}", "1", route.path))
    for route in app.routes if isinstance(route, APIRoute)
    for method in route.methods - SAFE
)

NOT_YET_WRITTEN = [(m, "/api/v1/route-added-later") for m in ("POST", "PUT", "PATCH", "DELETE")]


@pytest.fixture
def reached():
    paths = []

    async def stub(scope, receive, send):
        paths.append(scope["path"])
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4000})
            return
        await PlainTextResponse("reached")(scope, receive, send)

    with mock.patch.object(app.router, "middleware_stack", stub):
        yield paths


def send(method, path, origin):
    headers = {"host": "localhost"}
    if origin is not None:
        headers["origin"] = origin
    return TestClient(app).request(method, path, headers=headers)


def test_route_enumeration_covers_the_named_routes():
    assert len(EVERY_WRITE_ROUTE) >= len(NAMED)


@pytest.mark.parametrize("method,path", NAMED + EVERY_WRITE_ROUTE + NOT_YET_WRITTEN)
@pytest.mark.parametrize("origin", [FOREIGN, "null", ""])
def test_foreign_origin_write_never_reaches_routing(reached, method, path, origin):
    r = send(method, path, origin)
    assert r.status_code == 403
    assert reached == []


@pytest.mark.parametrize("method,path", NAMED)
@pytest.mark.parametrize("origin", [None, OWN])
def test_absent_or_own_origin_write_reaches_routing(reached, method, path, origin):
    assert send(method, path, origin).status_code == 200
    assert len(reached) == 1


@pytest.mark.parametrize("method", sorted(SAFE))
def test_safe_methods_with_foreign_origin_reach_routing(reached, method):
    assert send(method, "/health", FOREIGN).status_code == 200
    assert reached == ["/health"]


@pytest.mark.parametrize("path", [
    "/api/v1/livetiming/ws/x",
    "/api/v1/auth/vnc/abc/websockify",
    "/api/v1/socket-added-later",
])
def test_foreign_origin_websocket_never_reaches_routing(reached, path):
    with pytest.raises(WebSocketDenialResponse) as exc:
        with TestClient(app).websocket_connect(path, headers={"host": "localhost", "origin": FOREIGN}):
            pass
    assert exc.value.status_code == 403
    assert reached == []
