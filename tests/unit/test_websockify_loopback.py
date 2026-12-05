import asyncio
import inspect
import re
from unittest import mock

import pytest

from app.routers import auth
from app.services import gui_login


def _run_start_attempt():
    spawned = []
    probes = []

    async def fake_spawn(cmd, env):
        spawned.append(list(cmd))
        proc = mock.Mock()
        proc.returncode = None
        proc.pid = 1
        return proc

    async def fake_wait_tcp(host, port, timeout):
        probes.append((host, port))
        return True

    async def fake_wait_path(path, timeout):
        return True

    async def fake_login(*args, **kwargs):
        proc = mock.Mock()
        proc.returncode = None
        return proc

    async def fake_run_and_teardown(attempt):
        return None

    async def go():
        with mock.patch.object(gui_login, "_spawn", fake_spawn), \
             mock.patch.object(gui_login, "_wait_for_tcp", fake_wait_tcp), \
             mock.patch.object(gui_login, "_wait_for_path", fake_wait_path), \
             mock.patch.object(gui_login, "_run_and_teardown", fake_run_and_teardown), \
             mock.patch.object(gui_login.asyncio, "create_subprocess_exec", fake_login):
            result = await gui_login.start_attempt()
            await asyncio.sleep(0)
            attempt = gui_login._attempts[result["attempt_id"]]
            info = (attempt.ws_port, attempt.vnc_port)
            gui_login._release_display(attempt.display)
            gui_login._attempts.pop(result["attempt_id"], None)
            return info

    ws_port, vnc_port = asyncio.run(go())
    return spawned, probes, ws_port, vnc_port


@pytest.fixture(scope="module")
def run():
    return _run_start_attempt()


def _websockify(run):
    spawned = run[0]
    found = [c for c in spawned if c and c[0] == "websockify"]
    assert len(found) == 1
    return found[0]


def test_websockify_listen_argument_is_loopback_with_ws_port(run):
    cmd = _websockify(run)
    assert cmd[-1] == f"127.0.0.1:{run[2]}"


def test_websockify_listen_argument_is_not_a_bare_numeric_port(run):
    cmd = _websockify(run)
    assert not cmd[-1].isdigit()


def test_websockify_listen_argument_has_explicit_nonempty_address(run):
    cmd = _websockify(run)
    host, sep, port = cmd[-1].rpartition(":")
    assert sep == ":" and host != ""
    assert port == str(run[2])


def test_websockify_does_not_listen_on_all_interfaces(run):
    cmd = _websockify(run)
    joined = " ".join(cmd)
    assert "0.0.0.0" not in joined
    assert not cmd[-1].startswith(":")
    assert "[::]" not in joined


def test_websockify_has_no_fixed_target_argument(run):
    cmd = _websockify(run)
    assert f"localhost:{run[3]}" not in cmd
    assert f"127.0.0.1:{run[3]}" not in cmd


def test_websockify_web_flag_unchanged(run):
    cmd = _websockify(run)
    assert f"--web={gui_login.NOVNC_WEB_DIR}" in cmd
    assert len(cmd) == 5


def test_readiness_probe_for_websockify_connects_to_127_0_0_1(run):
    probes = run[1]
    assert ("127.0.0.1", run[2]) in probes
    assert all(host == "127.0.0.1" for host, _ in probes)


def test_http_proxy_connects_to_127_0_0_1():
    src = inspect.getsource(auth.vnc_http_proxy)
    assert 'f"http://127.0.0.1:{port}/' in src
    assert "localhost" not in src


def test_websocket_proxy_connects_to_127_0_0_1():
    src = inspect.getsource(auth._proxy_vnc_session)
    assert 'f"ws://127.0.0.1:{port}/websockify?token={token}"' in src
    assert "localhost" not in src


def test_no_other_websockify_spawn_in_module_uses_bare_port():
    src = inspect.getsource(gui_login)
    assert len(re.findall(r'"websockify"\s*,', src)) == 1
    assert gui_login.websockify_command(6080, "/t")[-1] == "127.0.0.1:6080"
