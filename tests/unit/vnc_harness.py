import asyncio
import glob
import itertools
import os
import pathlib
import shutil
import tempfile

import pytest

from app.services import gui_login


class FakeProc:
    def __init__(self, pid):
        self.pid = pid
        self.returncode = None
        self._done = asyncio.Event()

    async def wait(self):
        await self._done.wait()
        return self.returncode

    def finish(self, returncode):
        if self.returncode is None:
            self.returncode = returncode
        self._done.set()


class Rig:
    def __init__(self, monkeypatch, tmp_path):
        self.monkeypatch = monkeypatch
        self.tmpdir = tmp_path / "tmp"
        self.tmpdir.mkdir()
        self.fsroot = tmp_path / "fsroot"
        (self.fsroot / ".X11-unix").mkdir(parents=True)
        self.spawned = []
        self.login_argvs = []
        self.procs = []
        self.terminated = []
        self.fail_step = None
        self.hang_at = None
        self.hit = None
        self.terminate_raises = set()
        self.stubborn = set()
        self.login_exec_raises = False
        self._pids = itertools.count(4000)
        self._ports = itertools.count(41000)
        self._install()

    def _install(self):
        mp = self.monkeypatch
        mp.setenv("TMPDIR", str(self.tmpdir))
        mp.setattr(tempfile, "tempdir", str(self.tmpdir))
        real_path = pathlib.Path
        root = self.fsroot

        def fake_path(*parts):
            if len(parts) == 1 and str(parts[0]).startswith("/tmp/"):
                return real_path(root, str(parts[0])[5:])
            return real_path(*parts)

        mp.setattr(gui_login, "Path", fake_path)
        mp.setattr(gui_login, "ATTEMPT_RETENTION_S", 1000.0)
        mp.setattr(gui_login, "CHILD_SETTLE_S", 0.0, raising=False)
        mp.setattr(gui_login, "_free_tcp_port", lambda: next(self._ports))
        mp.setattr(gui_login, "_spawn", self._spawn)
        mp.setattr(gui_login, "_wait_for_path", self._wait_for_path)
        mp.setattr(gui_login, "_wait_for_tcp", self._wait_for_tcp)
        mp.setattr(gui_login, "_terminate_group", self._terminate_group)
        mp.setattr(asyncio, "create_subprocess_exec", self._login_exec)
        gui_login._attempts.clear()
        gui_login._claimed_displays.clear()

    async def _maybe_hang(self, point):
        if self.hang_at == point:
            if self.hit is not None:
                self.hit.set()
            await asyncio.Event().wait()

    def _new_proc(self):
        proc = FakeProc(next(self._pids))
        self.procs.append(proc)
        return proc

    async def _spawn(self, cmd, env):
        await asyncio.sleep(0)
        await self._maybe_hang(f"spawn_{cmd[0]}")
        proc = self._new_proc()
        self.spawned.append((list(cmd), proc))
        return proc

    async def _wait_for_path(self, path, timeout):
        await asyncio.sleep(0)
        await self._maybe_hang("xvfb_ready")
        return self.fail_step != "xvfb_ready"

    async def _wait_for_tcp(self, host, port, timeout):
        await asyncio.sleep(0)
        last = self.spawned[-1][0][0]
        step = "vnc_ready" if last == "x11vnc" else "ws_ready"
        await self._maybe_hang(step)
        return self.fail_step != step

    async def _login_exec(self, *cmd, **kwargs):
        await asyncio.sleep(0)
        await self._maybe_hang("login_exec")
        if self.login_exec_raises:
            raise OSError("cannot exec login")
        proc = self._new_proc()
        self.login_argvs.append(list(cmd))
        self.spawned.append((list(cmd), proc))
        return proc

    async def _terminate_group(self, proc, name, grace=3.0):
        if proc is None:
            return
        self.terminated.append(name)
        if name in self.terminate_raises:
            raise RuntimeError(f"cannot terminate {name}")
        if name in self.stubborn:
            return
        if proc.returncode is None:
            proc.finish(-15)

    def argv(self, name):
        found = [c for c, _ in self.spawned if c and c[0] == name]
        assert len(found) == 1, found
        return found[0]

    def proc_of(self, name):
        found = [p for c, p in self.spawned if c and c[0] == name]
        assert len(found) == 1
        return found[0]

    def login_proc(self):
        found = [p for c, p in self.spawned if c and c[0] == "dbus-run-session"]
        assert len(found) == 1
        return found[0]

    def vnc_port(self):
        argv = self.argv("x11vnc")
        return int(argv[argv.index("-rfbport") + 1])

    def ws_port(self):
        return int(self.argv("websockify")[-1].rsplit(":", 1)[1])

    def display(self):
        return int(self.argv("Xvfb")[1].lstrip(":"))

    def token_file(self):
        src = [a for a in self.argv("websockify") if a.startswith("--token-source=")]
        assert len(src) == 1
        return src[0].split("=", 1)[1]

    def token_dirs(self):
        return glob.glob(str(self.tmpdir / "f1u-vnc-*"))

    def write_lock(self, display, content):
        (self.fsroot / f".X{display}-lock").write_text(content)
        (self.fsroot / ".X11-unix" / f"X{display}").write_text("")

    def lock_exists(self, display):
        return (self.fsroot / f".X{display}-lock").exists()

    def socket_exists(self, display):
        return (self.fsroot / ".X11-unix" / f"X{display}").exists()

    def secret(self, attempt_id):
        claim = gui_login.claim_viewer(attempt_id)
        assert claim is not None
        gui_login.release_viewer(attempt_id)
        return claim[1]

    def run(self, fn):
        async def main():
            try:
                return await fn()
            finally:
                await self.cleanup()

        return asyncio.run(main())

    async def cleanup(self):
        for proc in self.procs:
            proc.finish(-9)
        tasks = [a.task for a in gui_login._attempts.values() if a.task is not None]
        for task in tasks:
            try:
                await asyncio.wait_for(task, 2)
            except BaseException:
                pass
        gui_login._attempts.clear()
        gui_login._claimed_displays.clear()

    def close(self):
        gui_login._attempts.clear()
        gui_login._claimed_displays.clear()
        shutil.rmtree(self.tmpdir, ignore_errors=True)
        shutil.rmtree(self.fsroot, ignore_errors=True)
        assert not os.path.exists(self.tmpdir)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    r = Rig(monkeypatch, tmp_path)
    try:
        yield r
    finally:
        r.close()
