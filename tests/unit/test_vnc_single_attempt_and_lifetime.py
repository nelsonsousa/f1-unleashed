import asyncio
import json
import math
import os
from pathlib import Path

import pytest

from app import settings
from app.services import gui_login
from tests.unit.vnc_harness import rig

DEFAULTS = Path(__file__).resolve().parents[2] / "app" / "defaults.json"


def _setting(monkeypatch, value, present=True):
    real = settings.get

    def fake(path, default=None):
        if path == "auth.loginAttemptMaxMinutes":
            return value if present else default
        return real(path, default)

    monkeypatch.setattr(settings, "get", fake)


def test_ac7_second_start_raises_while_attempt_is_running(rig):
    async def go():
        await gui_login.start_attempt()
        spawned_before = len(rig.spawned)
        claimed_before = set(gui_login._claimed_displays)
        ids_before = set(gui_login._attempts)
        with pytest.raises(gui_login.AttemptInProgress):
            await gui_login.start_attempt()
        return (len(rig.spawned) - spawned_before, claimed_before,
                set(gui_login._claimed_displays), ids_before, set(gui_login._attempts))

    extra, claimed_before, claimed_after, ids_before, ids_after = rig.run(go)
    assert extra == 0
    assert claimed_before == claimed_after
    assert ids_before == ids_after
    assert len(ids_after) == 1


def test_ac7_second_start_raises_while_attempt_is_starting(rig):
    gui_login._attempts["held"] = gui_login.LoginAttempt(attempt_id="held", status="starting")

    async def go():
        with pytest.raises(gui_login.AttemptInProgress):
            await gui_login.start_attempt()

    rig.run(go)
    assert rig.spawned == []
    assert gui_login._claimed_displays == set()


def test_ac7_error_message_is_non_empty(rig):
    gui_login._attempts["held"] = gui_login.LoginAttempt(attempt_id="held", status="running")

    async def go():
        with pytest.raises(gui_login.AttemptInProgress) as info:
            await gui_login.start_attempt()
        return str(info.value)

    assert rig.run(go).strip() != ""


def test_ac8_two_concurrent_starts_yield_exactly_one_attempt(rig):
    async def go():
        return await asyncio.gather(gui_login.start_attempt(), gui_login.start_attempt(),
                                    return_exceptions=True)

    results = rig.run(go)
    refused = [r for r in results if isinstance(r, gui_login.AttemptInProgress)]
    started = [r for r in results if isinstance(r, dict)]
    assert len(refused) == 1
    assert len(started) == 1
    assert len([c for c, _ in rig.spawned if c[0] == "Xvfb"]) == 1


def test_ac8_five_concurrent_starts_yield_exactly_one_attempt(rig):
    async def go():
        return await asyncio.gather(*[gui_login.start_attempt() for _ in range(5)],
                                    return_exceptions=True)

    results = rig.run(go)
    assert len([r for r in results if isinstance(r, dict)]) == 1
    assert len([r for r in results if isinstance(r, gui_login.AttemptInProgress)]) == 4


@pytest.mark.parametrize("status", ["success", "failed", "error", "expired"])
def test_ac9_finished_attempts_do_not_block_a_new_start(rig, status):
    gui_login._attempts["old"] = gui_login.LoginAttempt(attempt_id="old", status=status)

    async def go():
        return await gui_login.start_attempt()

    result = rig.run(go)
    assert result["attempt_id"] != "old"
    assert len(rig.spawned) == 4


def test_ac9_new_start_succeeds_after_previous_attempt_ends(rig):
    async def go():
        first = await gui_login.start_attempt()
        rig.login_proc().finish(0)
        await gui_login._attempts[first["attempt_id"]].task
        second = await gui_login.start_attempt()
        return first, second

    first, second = rig.run(go)
    assert first["attempt_id"] != second["attempt_id"]


def test_ac11_default_file_declares_fifteen_minutes():
    data = json.loads(DEFAULTS.read_text())
    assert data["auth"]["loginAttemptMaxMinutes"] == 15


@pytest.mark.parametrize("value,expected", [
    (15, 900.0), (1, 60.0), (0.5, 30.0), (60, 3600.0), ("2", 120.0), (2.5, 150.0),
])
def test_ac11_positive_finite_value_is_minutes_times_sixty(monkeypatch, value, expected):
    _setting(monkeypatch, value)
    assert gui_login.attempt_lifetime_s() == expected


@pytest.mark.parametrize("value", [
    "abc", "", None, float("nan"), float("inf"), float("-inf"), 0, -1, -0.5, "0", [], {},
])
def test_ac11_bad_value_falls_back_to_900(monkeypatch, value):
    _setting(monkeypatch, value)
    assert gui_login.attempt_lifetime_s() == 900.0


def test_ac11_missing_key_falls_back_to_900(monkeypatch):
    _setting(monkeypatch, None, present=False)
    assert gui_login.attempt_lifetime_s() == 900.0


def test_ac11_result_is_float_and_finite(monkeypatch):
    _setting(monkeypatch, 3)
    value = gui_login.attempt_lifetime_s()
    assert isinstance(value, float)
    assert math.isfinite(value)


def test_ac12_expiry_marks_expired_terminates_everything_and_frees_slot(rig):
    rig.monkeypatch.setattr(gui_login, "attempt_lifetime_s", lambda: 0.05)

    async def go():
        result = await gui_login.start_attempt()
        attempt_id = result["attempt_id"]
        directory = os.path.dirname(rig.token_file())
        display = rig.display()
        await gui_login._attempts[attempt_id].task
        status = gui_login.get_status(attempt_id)
        follow_up = await gui_login.start_attempt()
        return status, directory, display, follow_up

    status, directory, display, follow_up = rig.run(go)
    del display
    assert status["status"] == "expired"
    assert status["error"]
    assert {"login", "websockify", "x11vnc", "Xvfb"} <= set(rig.terminated)
    for cmd, proc in rig.spawned[:4]:
        assert proc.returncode is not None, cmd
    assert not os.path.exists(directory)
    assert follow_up["attempt_id"]


def test_ac12_setting_drives_expiry(rig, monkeypatch):
    _setting(monkeypatch, 0.001)

    async def go():
        result = await gui_login.start_attempt()
        await asyncio.wait_for(gui_login._attempts[result["attempt_id"]].task, 5)
        return gui_login.get_status(result["attempt_id"])

    assert rig.run(go)["status"] == "expired"


def test_ac12_attempt_that_exits_before_lifetime_is_not_expired(rig):
    rig.monkeypatch.setattr(gui_login, "attempt_lifetime_s", lambda: 30.0)

    async def go():
        result = await gui_login.start_attempt()
        rig.login_proc().finish(0)
        await gui_login._attempts[result["attempt_id"]].task
        return gui_login.get_status(result["attempt_id"])

    status = rig.run(go)
    assert status["status"] == "success"
    assert status["error"] is None


def test_ac12_expired_entry_is_evicted_after_retention(rig):
    rig.monkeypatch.setattr(gui_login, "attempt_lifetime_s", lambda: 0.02)
    rig.monkeypatch.setattr(gui_login, "ATTEMPT_RETENTION_S", 0.05)

    async def go():
        result = await gui_login.start_attempt()
        await gui_login._attempts[result["attempt_id"]].task
        present = gui_login.get_status(result["attempt_id"]) is not None
        await asyncio.sleep(0.2)
        return present, gui_login.get_status(result["attempt_id"])

    present, after = rig.run(go)
    assert present is True
    assert after is None


@pytest.mark.parametrize("mode", ["setup_fails", "run_and_exit"])
def test_ac13_no_display_exhaustion_after_101_attempts(rig, mode):
    async def go():
        for _ in range(101):
            if mode == "setup_fails":
                rig.fail_step = "vnc_ready"
                with pytest.raises(RuntimeError):
                    await gui_login.start_attempt()
            else:
                result = await gui_login.start_attempt()
                rig.login_proc().finish(0)
                await gui_login._attempts[result["attempt_id"]].task
            assert gui_login._claimed_displays == set()
            rig.spawned.clear()
            rig.fail_step = None
        result = await gui_login.start_attempt()
        return result, rig.display()

    result, display = rig.run(go)
    assert result["attempt_id"]
    assert 99 <= display <= 198


def test_ac13_cancelled_runs_do_not_leak_displays(rig):
    async def go():
        for _ in range(105):
            result = await gui_login.start_attempt()
            await gui_login.cancel_attempt(result["attempt_id"])
            await gui_login._attempts[result["attempt_id"]].task
            rig.spawned.clear()
        return await gui_login.start_attempt()

    assert rig.run(go)["attempt_id"]
    assert len(gui_login._claimed_displays) <= 1


@pytest.mark.parametrize("point", [
    "spawn_Xvfb", "xvfb_ready", "spawn_x11vnc", "vnc_ready", "spawn_websockify",
    "ws_ready", "login_exec",
])
def test_ac14_cancelled_start_leaves_nothing_behind(rig, point):
    rig.hang_at = point

    async def go():
        rig.hit = asyncio.Event()
        task = asyncio.create_task(gui_login.start_attempt())
        await asyncio.wait_for(rig.hit.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        leftover = dict(gui_login._attempts)
        claimed = set(gui_login._claimed_displays)
        dirs = rig.token_dirs()
        rig.hang_at = None
        follow_up = await gui_login.start_attempt()
        return leftover, claimed, dirs, follow_up

    leftover, claimed, dirs, follow_up = rig.run(go)
    assert leftover == {}
    assert claimed == set()
    assert dirs == []
    assert follow_up["attempt_id"]


@pytest.mark.parametrize("point", [
    "spawn_x11vnc", "vnc_ready", "spawn_websockify", "ws_ready", "login_exec",
])
def test_ac14_every_process_spawned_before_cancel_is_terminated(rig, point):
    rig.hang_at = point

    async def go():
        rig.hit = asyncio.Event()
        task = asyncio.create_task(gui_login.start_attempt())
        await asyncio.wait_for(rig.hit.wait(), 5)
        spawned = [p for _, p in rig.spawned]
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return spawned

    spawned = rig.run(go)
    assert spawned
    for proc in spawned:
        assert proc.returncode is not None
    assert rig.token_dirs() == []


def test_ac14_cancelled_start_does_not_block_next_start(rig):
    rig.hang_at = "vnc_ready"

    async def go():
        rig.hit = asyncio.Event()
        task = asyncio.create_task(gui_login.start_attempt())
        await asyncio.wait_for(rig.hit.wait(), 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        rig.hang_at = None
        rig.spawned.clear()
        return await gui_login.start_attempt()

    assert rig.run(go)["attempt_id"]


@pytest.mark.parametrize("failing", ["login", "websockify", "x11vnc", "Xvfb"])
def test_ac15_teardown_cleans_up_even_if_a_terminate_raises(rig, failing):
    async def go():
        result = await gui_login.start_attempt()
        attempt = gui_login._attempts[result["attempt_id"]]
        directory = os.path.dirname(rig.token_file())
        display = attempt.display
        rig.terminate_raises = {failing}
        with pytest.raises(RuntimeError):
            await gui_login._teardown(attempt)
        return directory, display

    directory, display = rig.run(go)
    assert not os.path.exists(directory)
    assert display not in gui_login._claimed_displays


def test_ac15_teardown_terminates_a_still_alive_login_process(rig):
    async def go():
        result = await gui_login.start_attempt()
        attempt = gui_login._attempts[result["attempt_id"]]
        assert rig.login_proc().returncode is None
        await gui_login._teardown(attempt)
        return rig.login_proc().returncode

    assert rig.run(go) is not None
    assert "login" in rig.terminated


def test_ac15_teardown_twice_is_harmless(rig):
    async def go():
        result = await gui_login.start_attempt()
        attempt = gui_login._attempts[result["attempt_id"]]
        await gui_login._teardown(attempt)
        await gui_login._teardown(attempt)

    rig.run(go)
    assert rig.token_dirs() == []


def _xvfb_attempt(rig, pid):
    proc = rig._new_proc()
    proc.pid = pid
    attempt = gui_login.LoginAttempt(attempt_id="x", display=120, xvfb=proc)
    gui_login._claimed_displays.add(120)
    return attempt


def test_ac16_stale_lock_with_own_pid_is_removed_with_socket(rig):
    attempt = _xvfb_attempt(rig, 7777)
    rig.write_lock(120, "      7777\n")

    async def go():
        await gui_login._teardown(attempt)

    rig.run(go)
    assert not rig.lock_exists(120)
    assert not rig.socket_exists(120)
    assert 120 not in gui_login._claimed_displays


def test_ac16_lock_with_other_pid_is_left_in_place(rig):
    attempt = _xvfb_attempt(rig, 7777)
    rig.write_lock(120, "      8888\n")

    async def go():
        await gui_login._teardown(attempt)

    rig.run(go)
    assert rig.lock_exists(120)
    assert rig.socket_exists(120)


@pytest.mark.parametrize("content", ["", "garbage", "12x", "\n"])
def test_ac16_unparsable_lock_is_left_in_place(rig, content):
    attempt = _xvfb_attempt(rig, 7777)
    rig.write_lock(120, content)

    async def go():
        await gui_login._teardown(attempt)

    rig.run(go)
    assert rig.lock_exists(120)


def test_ac16_nothing_removed_while_xvfb_still_running(rig):
    attempt = _xvfb_attempt(rig, 7777)
    rig.write_lock(120, "      7777\n")
    rig.stubborn = {"Xvfb"}

    async def go():
        await gui_login._teardown(attempt)
        return (attempt.xvfb.returncode, rig.lock_exists(120), rig.socket_exists(120))

    returncode, lock, sock = rig.run(go)
    assert returncode is None
    assert lock
    assert sock


def test_ac16_missing_lock_is_not_an_error(rig):
    attempt = _xvfb_attempt(rig, 7777)

    async def go():
        await gui_login._teardown(attempt)

    rig.run(go)
    assert 120 not in gui_login._claimed_displays


def test_ac16_removed_lock_makes_display_allocatable_again(rig):
    rig.write_lock(99, "      7777\n")
    proc = rig._new_proc()
    proc.pid = 7777
    attempt = gui_login.LoginAttempt(attempt_id="x", display=99, xvfb=proc)

    async def go():
        before = await gui_login._allocate_display()
        await gui_login._teardown(attempt)
        after = await gui_login._allocate_display()
        return before, after

    before, after = rig.run(go)
    assert before == 100
    assert after == 99
