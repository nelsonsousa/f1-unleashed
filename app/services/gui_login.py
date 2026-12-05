import asyncio
import logging
import math
import os
import secrets
import shutil
import signal
import socket
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from app import settings

logger = logging.getLogger("f1u.gui_login")

SCREEN_GEOMETRY = "1440x900x24"

LOGIN_GDB_ENV = "F1U_LOGIN_GDB"
GDB_LOG_PATH = settings.LOG_HOME / "login-gdb.txt"

NOVNC_WEB_DIR = "/usr/share/novnc/"

_DISPLAY_RANGE = range(99, 199)

XVFB_READY_TIMEOUT_S = 10.0
VNC_READY_TIMEOUT_S = 10.0
WEBSOCKIFY_READY_TIMEOUT_S = 10.0
CHILD_SETTLE_S = 1.0
TEARDOWN_GRACE_S = 3.0
ATTEMPT_RETENTION_S = 120.0
ATTEMPT_LIFETIME_DEFAULT_MIN = 15.0
LIVE_STATUSES = ("starting", "running")

if sys.platform not in ("linux", "darwin"):
    logger.warning(
        "gui_login: process-group teardown relies on POSIX signals; "
        "this module is intended for Linux containers, not %s", sys.platform)


class AttemptInProgress(RuntimeError):
    pass


@dataclass
class LoginAttempt:
    attempt_id: str
    status: str = "starting"
    error: Optional[str] = None
    display: Optional[int] = None
    vnc_port: Optional[int] = None
    ws_port: Optional[int] = None
    ws_token: Optional[str] = None
    token_dir: Optional[str] = None
    viewer_connected: bool = False
    created_at: float = field(default_factory=time.monotonic)
    xvfb: Optional["asyncio.subprocess.Process"] = None
    x11vnc: Optional["asyncio.subprocess.Process"] = None
    websockify: Optional["asyncio.subprocess.Process"] = None
    login_proc: Optional["asyncio.subprocess.Process"] = None
    task: Optional[asyncio.Task] = None


_attempts: dict[str, LoginAttempt] = {}
_claimed_displays: set[int] = set()
_display_lock = asyncio.Lock()


def _free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _allocate_display() -> int:
    async with _display_lock:
        for n in _DISPLAY_RANGE:
            if n in _claimed_displays:
                continue
            if Path(f"/tmp/.X{n}-lock").exists():
                continue
            _claimed_displays.add(n)
            return n
    raise RuntimeError("gui_login: no free X display in range "
                        f"{_DISPLAY_RANGE.start}-{_DISPLAY_RANGE.stop - 1}")


def _release_display(display: Optional[int]) -> None:
    if display is not None:
        _claimed_displays.discard(display)


def _clear_x_lock(display: Optional[int],
                  xvfb: Optional["asyncio.subprocess.Process"]) -> None:
    if display is None or xvfb is None or xvfb.returncode is None:
        return
    lock = Path(f"/tmp/.X{display}-lock")
    try:
        owner = int(lock.read_text().strip())
    except (OSError, ValueError):
        return
    if owner != xvfb.pid:
        return
    for path in (lock, Path(f"/tmp/.X11-unix/X{display}")):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning("gui_login: could not remove stale %s: %s", path, e)


def attempt_lifetime_s() -> float:
    val = settings.get("auth.loginAttemptMaxMinutes", ATTEMPT_LIFETIME_DEFAULT_MIN)
    try:
        minutes = float(val)
    except (TypeError, ValueError):
        minutes = ATTEMPT_LIFETIME_DEFAULT_MIN
    if not math.isfinite(minutes) or minutes <= 0:
        minutes = ATTEMPT_LIFETIME_DEFAULT_MIN
    return minutes * 60.0


def _live_attempt() -> Optional[LoginAttempt]:
    return next((a for a in _attempts.values() if a.status in LIVE_STATUSES), None)


def _write_token_file(attempt: LoginAttempt) -> str:
    attempt.token_dir = tempfile.mkdtemp(prefix="f1u-vnc-")
    path = os.path.join(attempt.token_dir, "tokens")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"{attempt.ws_token}: 127.0.0.1:{attempt.vnc_port}\n")
    return path


def _remove_token_dir(attempt: LoginAttempt) -> None:
    if attempt.token_dir is not None:
        shutil.rmtree(attempt.token_dir, ignore_errors=True)
        attempt.token_dir = None


def x11vnc_command(display: int, vnc_port: int) -> list:
    return ["x11vnc", "-display", f":{display}",
            "-rfbport", str(vnc_port),
            "-localhost", "-nopw", "-forever", "-nevershared", "-dontdisconnect", "-quiet",
            "-nosel", "-nosetclipboard", "-nosetprimary"]


def websockify_command(ws_port: int, token_file: str) -> list:
    return ["websockify", f"--web={NOVNC_WEB_DIR}",
            "--token-plugin=TokenFile", f"--token-source={token_file}",
            f"127.0.0.1:{ws_port}"]


async def _wait_for_path(path: Path, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        await asyncio.sleep(0.1)
    return False


async def _wait_for_tcp(host: str, port: int, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            _reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=0.5)
        except (ConnectionRefusedError, OSError, asyncio.TimeoutError):
            await asyncio.sleep(0.1)
            continue
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass
        return True
    return False


async def _require_running(proc: "asyncio.subprocess.Process", name: str) -> None:
    await asyncio.sleep(CHILD_SETTLE_S)
    if proc.returncode is not None:
        raise RuntimeError(f"{name} exited with status {proc.returncode} during start-up")


async def _spawn(cmd: list, env: dict) -> "asyncio.subprocess.Process":
    return await asyncio.create_subprocess_exec(
        *cmd,
        env=env,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True,
    )


async def _terminate_group(proc: Optional["asyncio.subprocess.Process"],
                            name: str, grace: float = TEARDOWN_GRACE_S) -> None:
    if proc is None or proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError as e:
        logger.warning("gui_login: SIGTERM to %s process group failed: %s", name, e)
    try:
        await asyncio.wait_for(proc.wait(), timeout=grace)
        return
    except asyncio.TimeoutError:
        pass
    logger.warning("gui_login: %s did not exit within %.1fs of SIGTERM, sending SIGKILL",
                    name, grace)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    except OSError as e:
        logger.warning("gui_login: SIGKILL to %s process group failed: %s", name, e)
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except asyncio.TimeoutError:
        logger.error("gui_login: %s process group would not die even after SIGKILL", name)


async def _teardown(attempt: LoginAttempt) -> None:
    try:
        await _terminate_group(attempt.login_proc, "login")
        await _terminate_group(attempt.websockify, "websockify")
        await _terminate_group(attempt.x11vnc, "x11vnc")
        await _terminate_group(attempt.xvfb, "Xvfb")
    finally:
        _clear_x_lock(attempt.display, attempt.xvfb)
        _remove_token_dir(attempt)
        _release_display(attempt.display)
        attempt.display = None


async def _evict_after(attempt_id: str, delay: float) -> None:
    await asyncio.sleep(delay)
    _attempts.pop(attempt_id, None)


async def _run_and_teardown(attempt: LoginAttempt) -> None:
    lifetime = attempt_lifetime_s()
    try:
        try:
            returncode = await asyncio.wait_for(attempt.login_proc.wait(), timeout=lifetime)
        except asyncio.TimeoutError:
            attempt.status = "expired"
            attempt.error = f"login window closed after {lifetime / 60:g} minutes"
            logger.warning("gui_login: attempt %s reached its %.0fs lifetime, tearing down",
                           attempt.attempt_id, lifetime)
        else:
            attempt.status = "success" if returncode == 0 else "failed"
            if returncode != 0:
                attempt.error = f"login process exited with status {returncode}"
    except Exception as e:
        attempt.status = "error"
        attempt.error = str(e)
        logger.exception("gui_login: error awaiting login subprocess for attempt %s",
                          attempt.attempt_id)
    finally:
        if attempt.status in LIVE_STATUSES:
            attempt.status = "error"
            attempt.error = "login attempt was cancelled"
        await _teardown(attempt)
        asyncio.create_task(_evict_after(attempt.attempt_id, ATTEMPT_RETENTION_S))


def login_command() -> list:
    login = [sys.executable, "-m", "app.cli.login"]
    if os.environ.get(LOGIN_GDB_ENV) != "1":
        return ["dbus-run-session", "--", *login]
    return [
        "dbus-run-session", "--",
        "gdb", "-q", "-batch", "--return-child-result",
        "-ex", "set pagination off",
        "-ex", "set debuginfod enabled on",
        "-ex", "set auto-solib-add off",
        "-ex", f"set logging file {GDB_LOG_PATH}",
        "-ex", "set logging overwrite on",
        "-ex", "set logging enabled on",
        "-ex", "run",
        "-ex", "sharedlibrary",
        "-ex", "bt full",
        "-ex", "thread apply all bt",
        "-ex", "info sharedlibrary",
        "--args", *login,
    ]


_LANG_VARS = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")


def _normalise_language(value: str) -> str:
    first = value.split(":", 1)[0]
    return first.split(".", 1)[0].split("@", 1)[0].strip()


def _is_c_locale(value: str) -> bool:
    return _normalise_language(value).upper() in ("", "C", "POSIX")


def _ensure_login_language(env: dict) -> None:
    effective = next((env[k] for k in _LANG_VARS if env.get(k)), "")
    if not _is_c_locale(effective):
        return
    env["LANGUAGE"] = "en_US:en"
    env["LANG"] = "en_US.UTF-8"


async def start_attempt() -> dict:
    if _live_attempt() is not None:
        raise AttemptInProgress(
            "A login window is already open. Close it, or wait for it to expire "
            f"(at most {attempt_lifetime_s() / 60:g} minutes), then try again.")
    attempt_id = uuid.uuid4().hex[:12]
    attempt = LoginAttempt(attempt_id=attempt_id, ws_token=secrets.token_urlsafe(32))
    _attempts[attempt_id] = attempt

    try:
        attempt.display = await _allocate_display()
        attempt.vnc_port = _free_tcp_port()
        attempt.ws_port = _free_tcp_port()

        env = os.environ.copy()

        attempt.xvfb = await _spawn(
            ["Xvfb", f":{attempt.display}", "-screen", "0", SCREEN_GEOMETRY,
             "-nolisten", "tcp"],
            env,
        )
        if not await _wait_for_path(
                Path(f"/tmp/.X11-unix/X{attempt.display}"), XVFB_READY_TIMEOUT_S):
            raise RuntimeError(
                f"Xvfb did not create its display socket within "
                f"{XVFB_READY_TIMEOUT_S}s")

        attempt.x11vnc = await _spawn(x11vnc_command(attempt.display, attempt.vnc_port), env)
        if not await _wait_for_tcp("127.0.0.1", attempt.vnc_port, VNC_READY_TIMEOUT_S):
            raise RuntimeError(
                f"x11vnc did not open port {attempt.vnc_port} within "
                f"{VNC_READY_TIMEOUT_S}s")
        await _require_running(attempt.x11vnc, "x11vnc")

        token_file = _write_token_file(attempt)
        attempt.websockify = await _spawn(websockify_command(attempt.ws_port, token_file), env)
        if not await _wait_for_tcp("127.0.0.1", attempt.ws_port, WEBSOCKIFY_READY_TIMEOUT_S):
            raise RuntimeError(
                f"websockify did not open port {attempt.ws_port} within "
                f"{WEBSOCKIFY_READY_TIMEOUT_S}s")
        await _require_running(attempt.websockify, "websockify")

        login_env = os.environ.copy()
        _ensure_login_language(login_env)
        login_env["DISPLAY"] = f":{attempt.display}"
        attempt.login_proc = await asyncio.create_subprocess_exec(
            *login_command(),
            env=login_env,
            start_new_session=True,
        )

        attempt.status = "running"
        attempt.task = asyncio.create_task(_run_and_teardown(attempt))

        return {
            "attempt_id": attempt_id,
            "vnc_path_prefix": f"/api/v1/auth/vnc/{attempt_id}",
        }
    except BaseException as e:
        attempt.status = "error"
        attempt.error = str(e) or type(e).__name__
        logger.error("gui_login: setup failed for attempt %s: %s", attempt_id, attempt.error)
        try:
            await _teardown(attempt)
        finally:
            _attempts.pop(attempt_id, None)
        raise


def get_status(attempt_id: str) -> Optional[dict]:
    attempt = _attempts.get(attempt_id)
    if attempt is None:
        return None
    return {
        "attempt_id": attempt.attempt_id,
        "status": attempt.status,
        "error": attempt.error,
    }


def get_ws_port(attempt_id: str) -> Optional[int]:
    attempt = _attempts.get(attempt_id)
    if attempt is None or attempt.status not in LIVE_STATUSES:
        return None
    return attempt.ws_port


def claim_viewer(attempt_id: str) -> Optional[tuple[int, str]]:
    attempt = _attempts.get(attempt_id)
    if attempt is None or attempt.status not in LIVE_STATUSES or attempt.viewer_connected:
        return None
    attempt.viewer_connected = True
    return attempt.ws_port, attempt.ws_token


def release_viewer(attempt_id: str) -> None:
    attempt = _attempts.get(attempt_id)
    if attempt is not None:
        attempt.viewer_connected = False


async def cancel_attempt(attempt_id: str) -> bool:
    attempt = _attempts.get(attempt_id)
    if attempt is None:
        return False
    if attempt.login_proc is not None and attempt.login_proc.returncode is None:
        await _terminate_group(attempt.login_proc, "login")
    return True


async def cancel_live_attempt() -> bool:
    attempt = _live_attempt()
    if attempt is None or attempt.task is None:
        return False
    await cancel_attempt(attempt.attempt_id)
    await asyncio.wait({attempt.task})
    return True
