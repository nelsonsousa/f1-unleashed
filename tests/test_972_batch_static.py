import json
import os
import py_compile
import re
import stat
import subprocess
import tempfile
import unittest

from tests._batch_support import BATCH_DIR, git, make_repo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCKERFILE = os.path.join(ROOT, "docker", "batch.Dockerfile")
RUN_SH = os.path.join(BATCH_DIR, "run.sh")
EM_DASH = chr(0x2014)


def batch_files():
    out = []
    for base, _dirs, files in os.walk(BATCH_DIR):
        if "__pycache__" in base:
            continue
        for f in files:
            out.append(os.path.join(base, f))
    return out


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


class StaticTests(unittest.TestCase):
    def test_all_python_compiles(self):
        tmp = tempfile.mkdtemp(prefix="b972-")
        for i, path in enumerate(p for p in batch_files() if p.endswith(".py")):
            py_compile.compile(path, cfile=os.path.join(tmp, "%d.pyc" % i), doraise=True)

    def test_shell_scripts_parse(self):
        for path in (RUN_SH, os.path.join(BATCH_DIR, "entrypoint.sh")):
            self.assertEqual(subprocess.run(["bash", "-n", path]).returncode, 0, path)
            self.assertTrue(os.stat(path).st_mode & stat.S_IXUSR, path)

    def test_json_files_parse(self):
        for path in batch_files():
            if path.endswith(".json"):
                json.loads(read(path))

    def test_no_em_dash_in_any_new_file(self):
        paths = batch_files() + [DOCKERFILE, os.path.join(ROOT, "tests", "_batch_support.py")]
        paths += [os.path.join(ROOT, "tests", n) for n in os.listdir(os.path.join(ROOT, "tests"))
                  if n.startswith("test_972_batch_")]
        for path in paths:
            self.assertNotIn(EM_DASH, read(path), path)

    def test_no_host_workspace_paths_in_image_files(self):
        for path in batch_files() + [DOCKERFILE]:
            self.assertNotIn("/workspace", read(path), path)

    def test_dockerfile_runner_is_entrypoint_and_not_root(self):
        text = read(DOCKERFILE)
        self.assertRegex(text, r'(?m)^ENTRYPOINT \["/opt/batch/entrypoint\.sh"\]$')
        users = re.findall(r"(?m)^USER (\S+)$", text)
        self.assertEqual(users[-1], "tester")
        self.assertIn("--uid 1000", text)

    def test_dockerfile_does_not_upgrade_or_embed_secrets(self):
        text = read(DOCKERFILE)
        self.assertNotIn("--upgrade", text)
        self.assertNotRegex(text.lower(), r"(password|secret|token|api_key)\s*=")
        self.assertIn("req.sha256", text)

    def test_dockerfile_copies_requirements_before_harness_for_layer_cache(self):
        text = read(DOCKERFILE)
        self.assertLess(text.index("COPY requirements.txt"), text.index("COPY docker/batch/"))

    def test_dockerfile_installs_curl_and_git(self):
        self.assertRegex(read(DOCKERFILE), r"apt-get install[^\n]*\bgit\b[^\n]*\bcurl\b")

    def test_compose_has_batch_service_and_existing_ones_intact(self):
        import yaml
        compose = yaml.safe_load(read(os.path.join(ROOT, "docker-compose.test.yml")))
        self.assertEqual(set(compose["services"]), {"pytest", "node-tests", "batch"})
        batch = compose["services"]["batch"]
        self.assertEqual(batch["network_mode"], "none")
        self.assertIn("/out", " ".join(batch["volumes"]))
        self.assertTrue(any(v.endswith(":/repo.git:ro") for v in batch["volumes"]))
        self.assertIn("${BATCH_COMMIT:-}", read(os.path.join(ROOT, "docker-compose.test.yml")))
        self.assertIn("pytest --cov=app --cov-report=term", compose["services"]["pytest"]["command"][-1])

    def test_readme_section_documents_command_and_not_covered(self):
        text = read(os.path.join(ROOT, "docker", "README.md"))
        for needle in ("## Batch verification image", "docker/batch/run.sh", "### Output folder",
                       "### Adding a scenario", "### Not covered", "--no-baseline-run"):
            self.assertIn(needle, text)


class RunShTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="b972-")
        self.src = os.path.join(self.tmp, "src")
        make_repo(self.src, {"a.txt": "x\n"})
        self.log = os.path.join(self.tmp, "docker.log")
        self.fake = os.path.join(self.tmp, "fakedocker")
        with open(self.fake, "w") as f:
            f.write('#!/bin/bash\necho "$@" >> "%s"\nexit "${FAKE_RC:-0}"\n' % self.log)
        os.chmod(self.fake, 0o755)

    def run_sh(self, args, cwd=None, rc=0):
        env = dict(os.environ, DOCKER=self.fake, FAKE_RC=str(rc))
        return subprocess.run(["bash", RUN_SH] + args, cwd=cwd or self.src, env=env,
                              capture_output=True, text=True)

    def calls(self):
        with open(self.log) as f:
            return f.read().splitlines()

    def test_last_line_is_absolute_host_output_path(self):
        out = os.path.join(self.tmp, "result")
        r = self.run_sh(["--commit", "HEAD", "--out", out])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], out)
        self.assertTrue(os.path.isdir(out))

    def test_relative_out_becomes_absolute(self):
        r = self.run_sh(["--commit", "HEAD", "--out", "rel-out"])
        self.assertEqual(r.stdout.strip().splitlines()[-1], os.path.join(self.src, "rel-out"))

    def test_docker_args_isolation_mounts_and_passthrough(self):
        out = os.path.join(self.tmp, "o")
        sha = git(self.src, "rev-parse", "HEAD")
        self.run_sh(["--commit", sha, "--baseline", sha, "--no-baseline-run", "--out", out,
                     "--cpus", "2", "--memory", "3g"])
        call = self.calls()[-1]
        self.assertIn("run --rm --network none --cpus 2 --memory 3g", call)
        self.assertIn("--user %d:%d" % (os.getuid(), os.getgid()), call)
        self.assertIn(os.path.join(os.path.realpath(self.src), ".git") + ":/repo.git:ro", call)
        self.assertIn(out + ":/out", call)
        self.assertIn("f1unleashed-batch --commit %s --baseline %s --no-baseline-run --cpus 2" % (sha, sha), call)
        self.assertNotIn("--out", call)

    def test_linked_worktree_mounts_common_dir(self):
        wt = os.path.join(self.tmp, "linked")
        git(self.src, "worktree", "add", "-q", wt, "-b", "side")
        self.run_sh(["--commit", "HEAD", "--out", os.path.join(self.tmp, "o")], cwd=wt)
        call = self.calls()[-1]
        self.assertIn(os.path.join(os.path.realpath(self.src), ".git") + ":/repo.git:ro", call)
        self.assertNotIn("linked/.git", call)

    def test_container_exit_code_propagates_and_path_still_last(self):
        out = os.path.join(self.tmp, "o")
        r = self.run_sh(["--commit", "HEAD", "--out", out], rc=1)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout.strip().splitlines()[-1], out)
        self.assertIn("exit code: 1", r.stdout)

    def test_build_flag_builds_first(self):
        self.run_sh(["--commit", "HEAD", "--build", "--out", os.path.join(self.tmp, "o")])
        calls = self.calls()
        self.assertTrue(calls[0].startswith("build -f "))
        self.assertIn("-t f1unleashed-batch", calls[0])
        self.assertTrue(calls[1].startswith("run "))

    def test_no_arguments_prints_usage_and_exits_two(self):
        r = self.run_sh([])
        self.assertEqual(r.returncode, 2)
        self.assertIn("usage", r.stderr)

    def test_outside_a_git_checkout_exits_two(self):
        r = self.run_sh(["--commit", "HEAD"], cwd=tempfile.mkdtemp(prefix="b972-"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("inside a checkout", r.stderr)


    def test_head_in_linked_worktree_passes_that_worktrees_sha(self):
        main_sha = git(self.src, "rev-parse", "HEAD")
        wt = os.path.join(self.tmp, "linked-sha")
        git(self.src, "worktree", "add", "-q", wt, "-b", "side-sha")
        with open(os.path.join(wt, "b.txt"), "w") as f:
            f.write("y\n")
        git(wt, "add", "-A")
        git(wt, "commit", "-q", "-m", "wt")
        wt_sha = git(wt, "rev-parse", "HEAD")
        self.assertNotEqual(wt_sha, main_sha)
        r = self.run_sh(["--commit", "HEAD", "--baseline", "HEAD~1",
                         "--out", os.path.join(self.tmp, "o")], cwd=wt)
        self.assertEqual(r.returncode, 0, r.stderr)
        call = self.calls()[-1]
        self.assertIn("--commit %s --baseline %s" % (wt_sha, main_sha), call)
        self.assertNotIn("--commit HEAD", call)

    def test_unresolvable_commit_exits_two_without_calling_docker(self):
        r = self.run_sh(["--commit", "no-such-ref", "--out", os.path.join(self.tmp, "o")])
        self.assertEqual(r.returncode, 2)
        self.assertIn("no-such-ref", r.stderr)
        self.assertFalse(os.path.exists(self.log))

    def test_unresolvable_baseline_exits_two_without_calling_docker(self):
        r = self.run_sh(["--commit", "HEAD", "--baseline", "no-such-ref",
                         "--out", os.path.join(self.tmp, "o")])
        self.assertEqual(r.returncode, 2)
        self.assertIn("no-such-ref", r.stderr)
        self.assertFalse(os.path.exists(self.log))

    def test_option_like_ref_exits_two_without_calling_docker(self):
        r = self.run_sh(["--commit", "--output=x", "--out", os.path.join(self.tmp, "o")])
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(self.log))

    def test_build_with_unresolvable_ref_does_not_build(self):
        r = self.run_sh(["--commit", "no-such-ref", "--build", "--out", os.path.join(self.tmp, "o")])
        self.assertEqual(r.returncode, 2)
        self.assertFalse(os.path.exists(self.log))


if __name__ == "__main__":
    unittest.main()
