import asyncio
import logging

import pytest
from fastapi.testclient import TestClient

from app import logging_config
from app.services import gui_login
from tests.unit.vnc_harness import rig

CANCEL_LIVE = "/api/v1/auth/browser-login"


def _exit_during_readiness(rig, name, delay):
    real = gui_login._wait_for_tcp

    async def fake(host, port, timeout):
        ready = await real(host, port, timeout)
        cmd, proc = rig.spawned[-1]
        if cmd[0] == name:
            if delay:
                asyncio.get_running_loop().call_later(delay, proc.finish, 1)
            else:
                proc.finish(1)
        return ready

    rig.monkeypatch.setattr(gui_login, "_wait_for_tcp", fake)


@pytest.mark.parametrize("name", ["x11vnc", "websockify"])
@pytest.mark.parametrize("delay", [0, 0.05])
def test_start_fails_when_child_exits_although_port_answers(rig, name, delay):
    rig.monkeypatch.setattr(gui_login, "CHILD_SETTLE_S", 0.3, raising=False)
    _exit_during_readiness(rig, name, delay)

    async def go():
        with pytest.raises(RuntimeError, match=name):
            await gui_login.start_attempt()
        return dict(gui_login._attempts), set(gui_login._claimed_displays), rig.token_dirs()

    attempts, claimed, dirs = rig.run(go)
    assert attempts == {}
    assert claimed == set()
    assert dirs == []
    assert rig.login_argvs == []


def test_cancelled_run_and_teardown_leaves_a_finished_status(rig):
    async def go():
        result = await gui_login.start_attempt()
        attempt = gui_login._attempts[result["attempt_id"]]
        await asyncio.sleep(0.01)
        attempt.task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await attempt.task
        status = attempt.status
        follow_up = await gui_login.start_attempt()
        return status, follow_up

    status, follow_up = rig.run(go)
    assert status not in gui_login.LIVE_STATUSES
    assert follow_up["attempt_id"]


def test_teardown_forgets_the_released_display(rig):
    async def go():
        result = await gui_login.start_attempt()
        attempt = gui_login._attempts[result["attempt_id"]]
        await gui_login._teardown(attempt)
        return attempt.display

    assert rig.run(go) is None


def test_cancel_live_attempt_frees_the_slot_before_returning(rig):
    async def go():
        first = await gui_login.start_attempt()
        cancelled = await gui_login.cancel_live_attempt()
        status = gui_login.get_status(first["attempt_id"])["status"]
        claimed = set(gui_login._claimed_displays)
        second = await gui_login.start_attempt()
        return cancelled, status, claimed, first, second

    cancelled, status, claimed, first, second = rig.run(go)
    assert cancelled is True
    assert status == "failed"
    assert claimed == set()
    assert first["attempt_id"] != second["attempt_id"]


@pytest.mark.parametrize("held", [None, "starting", "success"])
def test_cancel_live_attempt_without_a_running_window_returns_false(rig, held):
    if held:
        gui_login._attempts["held"] = gui_login.LoginAttempt(attempt_id="held", status=held)

    async def go():
        return await gui_login.cancel_live_attempt()

    assert rig.run(go) is False


@pytest.mark.parametrize("cancelled,code", [(True, 200), (False, 404)])
def test_cancel_route_without_an_id(monkeypatch, cancelled, code):
    from app.main import app

    async def fake():
        return cancelled

    monkeypatch.setattr(gui_login, "cancel_live_attempt", fake, raising=False)
    client = TestClient(app, base_url="http://localhost")
    assert client.delete(CANCEL_LIVE).status_code == code


def test_cancel_route_preflight_refuses_a_foreign_origin():
    from app.main import app

    client = TestClient(app, base_url="http://localhost")
    r = client.options(CANCEL_LIVE, headers={
        "Origin": "http://evil.example.com", "Access-Control-Request-Method": "DELETE"})
    assert r.status_code == 400
    assert "access-control-allow-origin" not in r.headers


def test_websockets_logger_never_goes_below_info(monkeypatch):
    names = ["", "uvicorn", "uvicorn.access", "uvicorn.error", "fastapi",
             "websockets", "websockets.client"]
    saved = [(logging.getLogger(n), logging.getLogger(n).level,
              list(logging.getLogger(n).handlers)) for n in names]
    monkeypatch.setattr(logging_config, "LOG_LEVEL", logging.DEBUG)
    try:
        logging_config.setup_logging()
        enabled = logging.getLogger("websockets.client").isEnabledFor(logging.DEBUG)
    finally:
        for log, level, handlers in saved:
            log.setLevel(level)
            log.handlers[:] = handlers
    assert enabled is False
