import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "github_release.sh"
REPO = "nelsonsousa/f1-unleashed"

STUB = r'''#!/usr/bin/env bash
printf '%s\n' "$*" >> "$STUB_DIR/calls"
case "$1 $2" in
  "api repos/"*)
    path=${2#*compare/}
    branch=${path%%...*}
    f="$STUB_DIR/compare_$branch"
    [ -f "$f" ] || { echo "gh: Not Found (HTTP 404)" >&2; exit 1; }
    cat "$f" ;;
  "release view")
    [ -f "$STUB_DIR/exists" ] || { echo "release not found" >&2; exit 1; }
    echo "https://github.com/x/releases/tag/$3" ;;
  "release create")
    while [ $# -gt 0 ]; do
      [ "$1" = "--notes-file" ] && cp "$2" "$STUB_DIR/notes"
      shift
    done
    touch "$STUB_DIR/exists" ;;
  *) exit 2 ;;
esac
'''


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                   cwd=cwd, check=True, capture_output=True)


class Env:
    def __init__(self, tmp_path):
        self.repo = tmp_path / "repo"
        self.stub = tmp_path / "stub"
        (self.repo / "scripts").mkdir(parents=True)
        self.stub.mkdir()
        shutil.copy(SCRIPT, self.repo / "scripts" / SCRIPT.name)
        gh = self.stub / "gh"
        gh.write_text(STUB)
        gh.chmod(0o755)
        _git(self.repo, "init", "-q")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "release: pit wall\n\nFaster pit wall.\n\n"
             "Co-Authored-By: Someone <a@example.com>\nClaude-Session: https://example.com/s")

    def tag(self, name, message=None):
        _git(self.repo, "tag", *(["-a", "-m", message] if message else []), name)

    def on(self, **statuses):
        for branch, status in statuses.items():
            (self.stub / f"compare_{branch}").write_text(status + "\n")

    def run(self, *args):
        env = dict(os.environ, PATH=f"{self.stub}{os.pathsep}{os.environ['PATH']}",
                   STUB_DIR=str(self.stub))
        return subprocess.run(["bash", str(self.repo / "scripts" / SCRIPT.name), *args],
                              env=env, capture_output=True, text=True, cwd=self.stub)

    def calls(self):
        f = self.stub / "calls"
        return f.read_text().splitlines() if f.exists() else []

    def creates(self):
        return [c for c in self.calls() if c.startswith("release create")]

    def notes(self):
        return (self.stub / "notes").read_text()


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_tag_on_main_creates_a_full_release_with_the_annotation_as_notes(env):
    env.tag("26.20.0-Melbourne", 'Melbourne "upgrade"\n\nNew pit wall.\n- faster replay')
    env.on(main="identical")
    r = env.run("26.20.0-Melbourne")
    assert r.returncode == 0, r.stderr
    [create] = env.creates()
    assert create.startswith(f"release create 26.20.0-Melbourne --repo {REPO} --verify-tag "
                             "--title 26.20.0-Melbourne --notes-file ")
    assert "--prerelease" not in create
    assert env.notes() == 'Melbourne "upgrade"\n\nNew pit wall.\n- faster replay\n'


def test_lightweight_tag_uses_the_commit_message_without_trailers(env):
    env.tag("26.20.0-Melbourne")
    env.on(main="behind")
    r = env.run("26.20.0-Melbourne")
    assert r.returncode == 0, r.stderr
    assert env.notes() == "release: pit wall\n\nFaster pit wall.\n"


def test_tag_only_on_next_is_a_prerelease(env):
    env.tag("26.20.0-Melbourne-preview")
    env.on(main="diverged", next="behind")
    r = env.run("26.20.0-Melbourne-preview")
    assert r.returncode == 0, r.stderr
    assert env.creates()[0].endswith("--prerelease")


def test_tag_on_neither_public_branch_is_refused(env):
    env.tag("26.20.0-Melbourne")
    env.on(main="ahead", next="diverged")
    r = env.run("26.20.0-Melbourne")
    assert r.returncode != 0
    assert "main" in r.stderr and "next" in r.stderr
    assert env.creates() == []


def test_tag_github_cannot_compare_is_refused(env):
    env.tag("26.20.0-Melbourne")
    r = env.run("26.20.0-Melbourne")
    assert r.returncode != 0
    assert "pushed" in r.stderr
    assert env.creates() == []


def test_tag_missing_locally_is_refused_before_calling_gh(env):
    r = env.run("26.20.0-Nowhere")
    assert r.returncode != 0
    assert "no such tag" in r.stderr
    assert env.calls() == []


def test_second_run_changes_nothing(env):
    env.tag("26.20.0-Melbourne")
    env.on(main="identical")
    assert env.run("26.20.0-Melbourne").returncode == 0
    r = env.run("26.20.0-Melbourne")
    assert r.returncode == 0, r.stderr
    assert "already exists" in r.stdout
    assert len(env.creates()) == 1


def test_dry_run_prints_the_release_and_creates_nothing(env):
    env.tag("26.20.0-Melbourne")
    env.on(main="identical")
    r = env.run("--dry-run", "26.20.0-Melbourne")
    assert r.returncode == 0, r.stderr
    assert "Dry run" in r.stdout and "Faster pit wall." in r.stdout
    assert env.creates() == []


def test_notes_file_replaces_the_tag_notes(env):
    env.tag("26.20.0-Melbourne")
    env.on(main="identical")
    (env.stub / "my notes.md").write_text("Hand written.\n")
    r = env.run("26.20.0-Melbourne", "--notes-file", "my notes.md")
    assert r.returncode == 0, r.stderr
    assert env.notes() == "Hand written.\n"


@pytest.mark.parametrize("args", [[], ["a", "b"], ["--bogus", "a"], ["a", "--notes-file"]])
def test_bad_arguments_print_usage(env, args):
    r = env.run(*args)
    assert r.returncode == 2
    assert "Usage" in r.stderr
    assert env.calls() == []
