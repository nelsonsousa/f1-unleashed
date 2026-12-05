import asyncio
import os
from unittest import mock

import pytest

from app.services import gui_login

LANG_VARS = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
FIXED = {"LANGUAGE": "en_US:en", "LANG": "en_US.UTF-8"}


def _run(environ):
    spawn_envs = []
    login = {}

    async def fake_spawn(cmd, env):
        spawn_envs.append((cmd[0], dict(env)))
        proc = mock.Mock()
        proc.returncode = None
        proc.pid = 1
        return proc

    async def fake_wait_tcp(host, port, timeout):
        return True

    async def fake_wait_path(path, timeout):
        return True

    async def fake_login(*args, **kwargs):
        login["args"] = args
        login["env"] = dict(kwargs["env"])
        proc = mock.Mock()
        proc.returncode = None
        return proc

    async def fake_run_and_teardown(attempt):
        return None

    base = {k: v for k, v in os.environ.items() if k not in LANG_VARS}
    base.update(environ)
    base["TEST_SENTINEL_PASSTHROUGH"] = "keepme"

    async def go():
        with mock.patch.dict(os.environ, base, clear=True), \
             mock.patch.object(gui_login, "_spawn", fake_spawn), \
             mock.patch.object(gui_login, "_wait_for_tcp", fake_wait_tcp), \
             mock.patch.object(gui_login, "_wait_for_path", fake_wait_path), \
             mock.patch.object(gui_login, "_run_and_teardown", fake_run_and_teardown), \
             mock.patch.object(gui_login.asyncio, "create_subprocess_exec", fake_login):
            result = await gui_login.start_attempt()
            await asyncio.sleep(0)
            attempt = gui_login._attempts[result["attempt_id"]]
            display = attempt.display
            gui_login._release_display(display)
            gui_login._attempts.pop(result["attempt_id"], None)
            after = dict(os.environ)
            return display, after

    display, after = asyncio.run(go())
    return login["env"], spawn_envs, display, base, after


@pytest.mark.parametrize("environ", [
    {"LANG": "C.UTF-8"},
    {},
    {"LANG": "C"},
    {"LANG": "POSIX"},
    {"LANG": "en_US.UTF-8", "LC_ALL": "C"},
    {"LANG": "de_DE.UTF-8", "LC_ALL": "C.UTF-8"},
    {"LANG": "", "LANGUAGE": "", "LC_ALL": ""},
    {"LANG": "de_DE.UTF-8", "LC_MESSAGES": "POSIX"},
    {"LANGUAGE": "C", "LANG": "de_DE.UTF-8"},
    {"LANGUAGE": "C:en", "LANG": "de_DE.UTF-8"},
])
def test_login_env_gets_en_us_when_effective_language_is_c_or_unset(environ):
    env, _, _, _, _ = _run(environ)
    assert env["LANGUAGE"] == FIXED["LANGUAGE"]
    assert env["LANG"] == FIXED["LANG"]


@pytest.mark.parametrize("environ", [
    {"LANG": "de_DE.UTF-8"},
    {"LANGUAGE": "nl_NL:nl"},
    {"LANGUAGE": "nl_NL:nl", "LANG": "C.UTF-8"},
    {"LANG": "C.UTF-8", "LC_ALL": "fr_FR.UTF-8"},
    {"LANG": "en_GB.UTF-8"},
])
def test_login_env_untouched_when_valid_language_already_set(environ):
    env, _, _, base, _ = _run(environ)
    for k in LANG_VARS:
        assert env.get(k) == base.get(k)


def test_login_env_sets_display_and_passes_through_rest_of_environ():
    env, _, display, base, _ = _run({"LANG": "C.UTF-8"})
    assert env["DISPLAY"] == f":{display}"
    assert env["TEST_SENTINEL_PASSTHROUGH"] == "keepme"
    assert env["PATH"] == base["PATH"]


def test_app_process_environ_is_not_modified():
    _, _, _, base, after = _run({"LANG": "C.UTF-8"})
    assert after == base
    assert after["LANG"] == "C.UTF-8"
    assert "LANGUAGE" not in after


def test_xvfb_x11vnc_websockify_env_do_not_get_language_change():
    _, spawn_envs, _, base, _ = _run({"LANG": "C.UTF-8"})
    names = [n for n, _ in spawn_envs]
    assert names == ["Xvfb", "x11vnc", "websockify"]
    for _, e in spawn_envs:
        assert e.get("LANG") == "C.UTF-8"
        assert "LANGUAGE" not in e
