import logging
import os
import re
import stat

import pytest

from app.services import gui_login
from tests.unit.vnc_harness import rig


def _start(rig):
    async def go():
        result = await gui_login.start_attempt()
        return result, rig.secret(result["attempt_id"])

    return rig.run(go)


def test_ac1_websockify_argv_is_exact_token_mode_command(rig):
    async def go():
        await gui_login.start_attempt()
        return (rig.argv("websockify"), rig.token_file(), rig.ws_port())

    argv, token_file, ws_port = rig.run(go)
    assert argv == ["websockify", "--web=/usr/share/novnc/", "--token-plugin=TokenFile",
                    f"--token-source={token_file}", f"127.0.0.1:{ws_port}"]


def test_ac1_websockify_has_no_bare_target_argument(rig):
    async def go():
        await gui_login.start_attempt()
        return rig.argv("websockify"), rig.vnc_port()

    argv, vnc_port = rig.run(go)
    bare = [a for a in argv[1:] if not a.startswith("--") and a != argv[-1]]
    assert bare == []
    assert not any(str(vnc_port) in a for a in argv)
    assert not any("localhost" in a for a in argv)


def test_ac1_listen_address_is_last_loopback_with_ws_port_and_differs_from_vnc_port(rig):
    async def go():
        await gui_login.start_attempt()
        return rig.argv("websockify"), rig.ws_port(), rig.vnc_port()

    argv, ws_port, vnc_port = rig.run(go)
    assert argv[-1] == f"127.0.0.1:{ws_port}"
    assert ws_port != vnc_port


def test_ac2_token_file_location_modes_and_exact_content(rig):
    async def go():
        result = await gui_login.start_attempt()
        path = rig.token_file()
        secret = rig.secret(result["attempt_id"])
        directory = os.path.dirname(path)
        return (path, directory, stat.S_IMODE(os.stat(directory).st_mode),
                stat.S_IMODE(os.stat(path).st_mode), open(path).read(), secret,
                rig.vnc_port())

    path, directory, dmode, fmode, content, secret, vnc_port = rig.run(go)
    assert os.path.basename(path) == "tokens"
    assert os.path.basename(directory).startswith("f1u-vnc-")
    assert os.path.dirname(directory) == str(rig.tmpdir)
    assert dmode == 0o700
    assert fmode == 0o600
    assert content == f"{secret}: 127.0.0.1:{vnc_port}\n"
    assert content.count("\n") == 1


@pytest.mark.parametrize("umask", [0o000, 0o022, 0o077])
def test_ac2_token_file_mode_is_0600_regardless_of_umask(rig, umask):
    old = os.umask(umask)
    try:
        async def go():
            await gui_login.start_attempt()
            path = rig.token_file()
            return (stat.S_IMODE(os.stat(path).st_mode),
                    stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode))

        fmode, dmode = rig.run(go)
    finally:
        os.umask(old)
    assert fmode == 0o600
    assert dmode == 0o700


def test_ac2_token_file_exists_before_websockify_is_spawned(rig):
    seen = {}
    original = rig._spawn

    async def spy(cmd, env):
        if cmd[0] == "websockify":
            src = [a for a in cmd if a.startswith("--token-source=")][0].split("=", 1)[1]
            seen["content"] = open(src).read()
        return await original(cmd, env)

    rig.monkeypatch.setattr(gui_login, "_spawn", spy)

    async def go():
        result = await gui_login.start_attempt()
        return rig.secret(result["attempt_id"]), rig.vnc_port()

    secret, vnc_port = rig.run(go)
    assert seen["content"] == f"{secret}: 127.0.0.1:{vnc_port}\n"


def test_ac3_secret_is_urlsafe_and_at_least_43_characters(rig):
    _, secret = _start(rig)
    assert len(secret) >= 43
    assert re.fullmatch(r"[A-Za-z0-9_-]+", secret)


def test_ac3_secrets_differ_between_attempts(rig):
    async def go():
        first = await gui_login.start_attempt()
        s1 = rig.secret(first["attempt_id"])
        await gui_login.cancel_attempt(first["attempt_id"])
        await gui_login._attempts[first["attempt_id"]].task
        second = await gui_login.start_attempt()
        return s1, rig.secret(second["attempt_id"])

    s1, s2 = rig.run(go)
    assert s1 != s2


def test_ac3_secret_not_in_start_attempt_return_value(rig):
    result, secret = _start(rig)
    assert secret not in repr(result)
    assert set(result) == {"attempt_id", "vnc_path_prefix"}


def test_ac3_secret_not_in_status_result(rig):
    async def go():
        result = await gui_login.start_attempt()
        return gui_login.get_status(result["attempt_id"]), rig.secret(result["attempt_id"])

    status, secret = rig.run(go)
    assert secret not in repr(status)
    assert set(status) == {"attempt_id", "status", "error"}


def test_ac3_secret_not_in_any_spawned_argv(rig):
    async def go():
        result = await gui_login.start_attempt()
        return rig.secret(result["attempt_id"])

    secret = rig.run(go)
    assert len(rig.spawned) == 4
    for cmd, _ in rig.spawned:
        assert not any(secret in part for part in cmd), cmd


def test_ac3_secret_not_in_any_log_record_during_start_and_teardown(rig, caplog):
    caplog.set_level(logging.DEBUG)

    async def go():
        result = await gui_login.start_attempt()
        secret = rig.secret(result["attempt_id"])
        await gui_login.cancel_attempt(result["attempt_id"])
        await gui_login._attempts[result["attempt_id"]].task
        return secret

    secret = rig.run(go)
    assert caplog.records
    for record in caplog.records:
        assert secret not in record.getMessage()
        assert secret not in (record.exc_text or "")


def test_ac3_secret_not_in_log_when_setup_fails(rig, caplog):
    caplog.set_level(logging.DEBUG)
    seen = {}
    original = rig._spawn

    async def spy(cmd, env):
        if cmd[0] == "websockify":
            src = [a for a in cmd if a.startswith("--token-source=")][0].split("=", 1)[1]
            seen["secret"] = open(src).read().split(":", 1)[0]
        return await original(cmd, env)

    rig.monkeypatch.setattr(gui_login, "_spawn", spy)
    rig.fail_step = "ws_ready"

    async def go():
        with pytest.raises(RuntimeError):
            await gui_login.start_attempt()

    rig.run(go)
    assert len(seen["secret"]) >= 43
    assert caplog.records
    for record in caplog.records:
        assert seen["secret"] not in record.getMessage()


def test_ac5_token_directory_removed_after_normal_exit(rig):
    async def go():
        result = await gui_login.start_attempt()
        directory = os.path.dirname(rig.token_file())
        assert os.path.isdir(directory)
        rig.login_proc().finish(0)
        await gui_login._attempts[result["attempt_id"]].task
        return directory, gui_login.get_status(result["attempt_id"])["status"]

    directory, status = rig.run(go)
    assert status == "success"
    assert not os.path.exists(directory)
    assert rig.token_dirs() == []


def test_ac5_token_directory_removed_after_nonzero_exit(rig):
    async def go():
        result = await gui_login.start_attempt()
        directory = os.path.dirname(rig.token_file())
        rig.login_proc().finish(3)
        await gui_login._attempts[result["attempt_id"]].task
        return directory, gui_login.get_status(result["attempt_id"])["status"]

    directory, status = rig.run(go)
    assert status == "failed"
    assert not os.path.exists(directory)


def test_ac5_token_directory_removed_after_cancel(rig):
    async def go():
        result = await gui_login.start_attempt()
        directory = os.path.dirname(rig.token_file())
        assert await gui_login.cancel_attempt(result["attempt_id"]) is True
        await gui_login._attempts[result["attempt_id"]].task
        return directory

    directory = rig.run(go)
    assert not os.path.exists(directory)
    assert rig.token_dirs() == []


def test_ac5_token_directory_removed_after_lifetime_expiry(rig):
    rig.monkeypatch.setattr(gui_login, "attempt_lifetime_s", lambda: 0.05)

    async def go():
        result = await gui_login.start_attempt()
        directory = os.path.dirname(rig.token_file())
        await gui_login._attempts[result["attempt_id"]].task
        return directory

    directory = rig.run(go)
    assert not os.path.exists(directory)


@pytest.mark.parametrize("step", ["xvfb_ready", "vnc_ready", "ws_ready"])
def test_ac5_no_token_directory_left_when_readiness_step_fails(rig, step):
    rig.fail_step = step

    async def go():
        with pytest.raises(RuntimeError):
            await gui_login.start_attempt()

    rig.run(go)
    assert rig.token_dirs() == []
    assert gui_login._attempts == {}


def test_ac5_no_token_directory_left_when_login_exec_fails(rig):
    rig.login_exec_raises = True

    async def go():
        with pytest.raises(OSError):
            await gui_login.start_attempt()

    rig.run(go)
    assert rig.token_dirs() == []
    assert len(rig.terminated) == 3


def test_ac5_no_token_directory_left_when_websockify_spawn_raises(rig):
    original = rig._spawn

    async def boom(cmd, env):
        if cmd[0] == "websockify":
            raise OSError("no such binary")
        return await original(cmd, env)

    rig.monkeypatch.setattr(gui_login, "_spawn", boom)

    async def go():
        with pytest.raises(OSError):
            await gui_login.start_attempt()

    rig.run(go)
    assert rig.token_dirs() == []
    assert gui_login._attempts == {}
