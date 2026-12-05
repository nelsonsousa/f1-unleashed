import contextlib
import io
import os
import re
import subprocess
import tempfile
import unittest

from tests._batch_support import BATCH_DIR, git, make_repo
import run_batch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RUN_SH = os.path.join(BATCH_DIR, "run.sh")
COMPOSE = os.path.join(ROOT, "docker-compose.test.yml")


class NoExec:
    def __getattr__(self, name):
        raise AssertionError("executor must not be used: %s" % name)


class RunShEqualsFormTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="b972f3-")
        self.src = os.path.join(self.tmp, "src")
        make_repo(self.src, {"a.txt": "x\n"})
        self.main_sha = git(self.src, "rev-parse", "HEAD")
        self.log = os.path.join(self.tmp, "docker.log")
        self.fake = os.path.join(self.tmp, "fakedocker")
        with open(self.fake, "w") as f:
            f.write('#!/bin/bash\necho "$@" >> "%s"\nexit 0\n' % self.log)
        os.chmod(self.fake, 0o755)
        self.wt = os.path.join(self.tmp, "linked")
        git(self.src, "worktree", "add", "-q", self.wt, "-b", "side")
        with open(os.path.join(self.wt, "b.txt"), "w") as f:
            f.write("y\n")
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-q", "-m", "wt")
        self.wt_sha = git(self.wt, "rev-parse", "HEAD")

    def run_sh(self, args):
        env = dict(os.environ, DOCKER=self.fake)
        return subprocess.run(["bash", RUN_SH] + args, cwd=self.wt, env=env,
                              capture_output=True, text=True)

    def calls(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def test_equals_form_is_resolved_on_the_host(self):
        r = self.run_sh(["--commit=HEAD", "--baseline=HEAD~1", "--out", os.path.join(self.tmp, "o")])
        self.assertEqual(r.returncode, 0, r.stderr)
        call = self.calls()[-1]
        self.assertIn("--commit=%s --baseline=%s" % (self.wt_sha, self.main_sha), call)
        self.assertNotIn("HEAD", call)

    def test_equals_form_unresolvable_exits_two_without_docker(self):
        r = self.run_sh(["--commit=no-such-ref", "--out", os.path.join(self.tmp, "o")])
        self.assertEqual(r.returncode, 2)
        self.assertIn("no-such-ref", r.stderr)
        self.assertFalse(os.path.exists(self.log))

    def test_equals_form_empty_value_exits_two_without_docker(self):
        r = self.run_sh(["--commit=", "--out", os.path.join(self.tmp, "o")])
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(self.log))


class AbbreviationTests(unittest.TestCase):
    def parse_exit(self, argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                run_batch.parse_args(argv, BATCH_DIR)
        return cm.exception.code

    def test_abbreviated_commit_is_rejected(self):
        self.assertEqual(self.parse_exit(["--comm", "HEAD"]), 2)

    def test_abbreviated_baseline_equals_form_is_rejected(self):
        self.assertEqual(self.parse_exit(["--commit", "a" * 40, "--base=HEAD~1"]), 2)


class SymbolicOrEmptyCommitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="b972f3-")
        self.repo = os.path.join(self.tmp, "r")
        self.sha = make_repo(self.repo, {"a.txt": "x\n"})

    def main_with(self, commit):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = run_batch.main(["--commit", commit, "--baseline", self.sha, "--repo",
                                   os.path.join(self.repo, ".git"), "--out", os.path.join(self.tmp, "o"),
                                   "--work", os.path.join(self.tmp, "w")], NoExec())
        return code, err.getvalue()

    def test_empty_commit_exits_two_with_message(self):
        code, err = self.main_with("")
        self.assertEqual(code, 2, err)
        self.assertIn("BATCH_COMMIT", err)

    def test_literal_head_exits_two_with_message(self):
        code, err = self.main_with("HEAD")
        self.assertEqual(code, 2, err)
        self.assertIn("symbolic", err)


class ComposeNoRequiredVarTests(unittest.TestCase):
    def text(self):
        with open(COMPOSE, encoding="utf-8") as f:
            return f.read()

    def test_batch_commit_uses_empty_default(self):
        self.assertIn("${BATCH_COMMIT:-}", self.text())

    def test_no_required_interpolation_anywhere(self):
        self.assertIsNone(re.search(r"\$\{[^}]*:\?", self.text()))
        self.assertIsNone(re.search(r"\$\{[^}]*\?", self.text()))


if __name__ == "__main__":
    unittest.main()
