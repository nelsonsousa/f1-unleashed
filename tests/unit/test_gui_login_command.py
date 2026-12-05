import sys
import unittest
from pathlib import Path
from unittest import mock

from app.services import gui_login


class LoginCommandTest(unittest.TestCase):

    def test_default_runs_the_login_module_under_dbus_without_gdb(self):
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop(gui_login.LOGIN_GDB_ENV, None)
            cmd = gui_login.login_command()
        self.assertEqual(cmd, ["dbus-run-session", "--", sys.executable, "-m", "app.cli.login"])

    def test_gdb_flag_wraps_the_login_module_and_writes_a_backtrace_file(self):
        with mock.patch.dict("os.environ", {gui_login.LOGIN_GDB_ENV: "1"}):
            cmd = gui_login.login_command()
        self.assertEqual(cmd[:2], ["dbus-run-session", "--"])
        self.assertEqual(cmd[2], "gdb")
        self.assertIn("-batch", cmd)
        self.assertIn("--return-child-result", cmd)
        tail = cmd[cmd.index("--args"):]
        self.assertEqual(tail, ["--args", sys.executable, "-m", "app.cli.login"])
        joined = " ".join(cmd)
        self.assertIn("bt full", joined)
        self.assertIn("thread apply all bt", joined)
        self.assertIn(str(gui_login.GDB_LOG_PATH), joined)

    def test_flag_values_other_than_one_leave_gdb_off(self):
        for value in ("", "0", "false", "no"):
            with self.subTest(value=value), mock.patch.dict("os.environ", {gui_login.LOGIN_GDB_ENV: value}):
                self.assertNotIn("gdb", gui_login.login_command())

    def test_backtrace_file_sits_next_to_the_login_log(self):
        self.assertEqual(Path(gui_login.GDB_LOG_PATH).name, "login-gdb.txt")


class GdbCommandOrderTest(unittest.TestCase):

    def _gdb_ex_commands(self):
        with mock.patch.dict("os.environ", {gui_login.LOGIN_GDB_ENV: "1"}):
            cmd = gui_login.login_command()
        return cmd, [cmd[i + 1] for i, a in enumerate(cmd[:-1]) if a == "-ex"]

    def _index(self, commands, prefix):
        for i, c in enumerate(commands):
            if c == prefix or c.startswith(prefix + " "):
                return i
        self.fail("no -ex command %r in %r" % (prefix, commands))

    def test_auto_solib_add_is_turned_off_before_run(self):
        _, ex = self._gdb_ex_commands()
        self.assertIn("set auto-solib-add off", ex)
        self.assertLess(ex.index("set auto-solib-add off"), self._index(ex, "run"))

    def test_debuginfod_stays_enabled(self):
        _, ex = self._gdb_ex_commands()
        self.assertIn("set debuginfod enabled on", ex)

    def test_sharedlibrary_is_loaded_after_run_and_before_backtrace(self):
        _, ex = self._gdb_ex_commands()
        run = self._index(ex, "run")
        lib = self._index(ex, "sharedlibrary")
        bt = self._index(ex, "bt full")
        self.assertLess(run, lib)
        self.assertLess(lib, bt)

    def test_sharedlibrary_loads_all_libraries_without_a_pattern(self):
        _, ex = self._gdb_ex_commands()
        self.assertIn("sharedlibrary", ex)

    def test_thread_backtrace_and_library_listing_come_after_run(self):
        _, ex = self._gdb_ex_commands()
        run = self._index(ex, "run")
        self.assertLess(run, self._index(ex, "thread apply all bt"))
        self.assertLess(run, self._index(ex, "info sharedlibrary"))

    def test_logging_is_enabled_before_run(self):
        _, ex = self._gdb_ex_commands()
        run = self._index(ex, "run")
        enabled = [i for i, c in enumerate(ex) if c.startswith("set logging") and "enabled" in c]
        self.assertTrue(enabled, ex)
        self.assertTrue(all(i < run for i in enabled))
        self.assertTrue(any(str(gui_login.GDB_LOG_PATH) in c for c in ex))

    def test_pagination_is_off_before_run(self):
        _, ex = self._gdb_ex_commands()
        self.assertLess(self._index(ex, "set pagination off"), self._index(ex, "run"))

    def test_gdb_path_still_ends_with_args_and_the_login_command(self):
        cmd, _ = self._gdb_ex_commands()
        self.assertEqual(cmd[-4:], ["--args", sys.executable, "-m", "app.cli.login"])

    def test_default_path_has_no_gdb_commands(self):
        with mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop(gui_login.LOGIN_GDB_ENV, None)
            cmd = gui_login.login_command()
        self.assertNotIn("-ex", cmd)
        self.assertNotIn("sharedlibrary", " ".join(cmd))
        self.assertEqual(cmd, ["dbus-run-session", "--", sys.executable, "-m", "app.cli.login"])


if __name__ == "__main__":
    unittest.main()
