import pytest

from app.services import gui_login
from tests.unit.vnc_harness import rig


def _x11vnc_argv(rig):
    async def go():
        await gui_login.start_attempt()
        return rig.argv("x11vnc"), rig.vnc_port(), rig.display()

    return rig.run(go)


def test_ac17_x11vnc_refuses_second_viewer_flags_present(rig):
    argv, _, _ = _x11vnc_argv(rig)
    assert "-nevershared" in argv
    assert "-dontdisconnect" in argv


def test_ac17_x11vnc_does_not_use_shared(rig):
    argv, _, _ = _x11vnc_argv(rig)
    assert "-shared" not in argv
    assert "-alwaysshared" not in argv


@pytest.mark.parametrize("flag", [
    "-localhost", "-nopw", "-forever", "-quiet", "-nosel", "-nosetclipboard", "-nosetprimary",
])
def test_ac17_existing_x11vnc_flags_still_present(rig, flag):
    argv, _, _ = _x11vnc_argv(rig)
    assert flag in argv


def test_ac17_x11vnc_rfbport_is_the_attempts_vnc_port_and_display_matches(rig):
    argv, vnc_port, display = _x11vnc_argv(rig)
    assert argv[argv.index("-rfbport") + 1] == str(vnc_port)
    assert argv[argv.index("-display") + 1] == f":{display}"


def test_ac17_websockify_token_target_matches_x11vnc_port(rig):
    async def go():
        result = await gui_login.start_attempt()
        return open(rig.token_file()).read(), rig.vnc_port(), rig.secret(result["attempt_id"])

    content, vnc_port, secret = rig.run(go)
    assert content == f"{secret}: 127.0.0.1:{vnc_port}\n"


def test_ac18_claim_viewer_returns_port_and_secret_once(rig):
    async def go():
        result = await gui_login.start_attempt()
        attempt_id = result["attempt_id"]
        first = gui_login.claim_viewer(attempt_id)
        second = gui_login.claim_viewer(attempt_id)
        return first, second, rig.ws_port()

    first, second, ws_port = rig.run(go)
    assert first is not None
    assert first[0] == ws_port
    assert len(first[1]) >= 43
    assert second is None


def test_ac19_release_viewer_frees_the_slot(rig):
    async def go():
        result = await gui_login.start_attempt()
        attempt_id = result["attempt_id"]
        first = gui_login.claim_viewer(attempt_id)
        gui_login.release_viewer(attempt_id)
        again = gui_login.claim_viewer(attempt_id)
        return first, again

    first, again = rig.run(go)
    assert again == first


def test_ac19_release_without_claim_is_harmless(rig):
    async def go():
        result = await gui_login.start_attempt()
        gui_login.release_viewer(result["attempt_id"])
        gui_login.release_viewer(result["attempt_id"])
        return gui_login.claim_viewer(result["attempt_id"])

    assert rig.run(go) is not None


def test_ac19_release_unknown_attempt_is_harmless():
    gui_login.release_viewer("does-not-exist")


def test_ac20_claim_unknown_attempt_returns_none():
    assert gui_login.claim_viewer("does-not-exist") is None


@pytest.mark.parametrize("status", ["success", "failed", "error", "expired"])
def test_ac20_claim_finished_attempt_returns_none(rig, status):
    gui_login._attempts["old"] = gui_login.LoginAttempt(
        attempt_id="old", status=status, ws_port=4242, ws_token="t" * 43)
    assert gui_login.claim_viewer("old") is None


def test_ac20_claim_after_attempt_ends_returns_none(rig):
    async def go():
        result = await gui_login.start_attempt()
        rig.login_proc().finish(0)
        await gui_login._attempts[result["attempt_id"]].task
        return gui_login.claim_viewer(result["attempt_id"])

    assert rig.run(go) is None


def test_ac18_viewer_slot_is_per_attempt(rig):
    gui_login._attempts["a"] = gui_login.LoginAttempt(
        attempt_id="a", status="running", ws_port=4001, ws_token="a" * 43)
    gui_login._attempts["b"] = gui_login.LoginAttempt(
        attempt_id="b", status="running", ws_port=4002, ws_token="b" * 43)
    assert gui_login.claim_viewer("a") == (4001, "a" * 43)
    assert gui_login.claim_viewer("b") == (4002, "b" * 43)
    assert gui_login.claim_viewer("a") is None
