import asyncio
from unittest import mock

import pytest

from app.services import gui_login


def _run_start_attempt():
    spawned = []

    async def fake_spawn(cmd, env):
        spawned.append(list(cmd))
        proc = mock.Mock()
        proc.returncode = None
        proc.pid = 1
        return proc

    async def fake_wait_tcp(host, port, timeout):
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
            info = (attempt.vnc_port, attempt.ws_port)
            gui_login._release_display(attempt.display)
            gui_login._attempts.pop(result["attempt_id"], None)
            return info

    vnc_port, ws_port = asyncio.run(go())
    return spawned, vnc_port, ws_port


@pytest.fixture(scope="module")
def run():
    return _run_start_attempt()


def _single(run, name):
    found = [c for c in run[0] if c and c[0] == name]
    assert len(found) == 1
    return found[0]


def test_x11vnc_command_contains_nosel(run):
    assert "-nosel" in _single(run, "x11vnc")


def test_x11vnc_command_contains_nosetclipboard(run):
    assert "-nosetclipboard" in _single(run, "x11vnc")


def test_x11vnc_command_contains_nosetprimary(run):
    assert "-nosetprimary" in _single(run, "x11vnc")


def test_x11vnc_selection_flags_each_appear_exactly_once(run):
    cmd = _single(run, "x11vnc")
    for flag in ("-nosel", "-nosetclipboard", "-nosetprimary"):
        assert cmd.count(flag) == 1


def test_x11vnc_existing_flags_still_present(run):
    cmd = _single(run, "x11vnc")
    for flag in ("-localhost", "-nopw", "-forever", "-quiet"):
        assert flag in cmd
    assert cmd[cmd.index("-rfbport") + 1] == str(run[1])
    assert "-display" in cmd


def test_websockify_command_has_no_selection_flags(run):
    cmd = _single(run, "websockify")
    for flag in ("-nosel", "-nosetclipboard", "-nosetprimary"):
        assert flag not in cmd
    assert cmd[0] == "websockify"
    assert f"localhost:{run[1]}" not in cmd


def test_only_x11vnc_command_carries_selection_flags(run):
    flags = {"-nosel", "-nosetclipboard", "-nosetprimary"}
    carriers = [c[0] for c in run[0] if flags & set(c)]
    assert carriers == ["x11vnc"]
