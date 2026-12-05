import json
import re
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[2] / "Dockerfile"


def _logical_lines():
    text = DOCKERFILE.read_text()
    text = re.sub(r"\\\s*\n", " ", text)
    return [line.strip() for line in text.splitlines() if line.strip()]


def _apt_install_packages():
    packages = set()
    for line in _logical_lines():
        if not line.startswith("RUN"):
            continue
        for segment in line.split("&&"):
            tokens = segment.split()
            if "apt-get" in tokens and "install" in tokens:
                after = tokens[tokens.index("install") + 1:]
                packages.update(t for t in after if not t.startswith("-"))
    return packages


def _entrypoint():
    found = [l for l in _logical_lines() if l.upper().startswith("ENTRYPOINT")]
    assert len(found) == 1
    return found[0][len("ENTRYPOINT"):].strip()


def test_dockerfile_apt_install_includes_tini():
    assert "tini" in _apt_install_packages()


def test_dockerfile_entrypoint_is_exec_form():
    parsed = json.loads(_entrypoint())
    assert isinstance(parsed, list)


def test_dockerfile_entrypoint_runs_tini_as_pid_one_before_app_entrypoint():
    parsed = json.loads(_entrypoint())
    assert parsed[0] == "/usr/bin/tini"
    assert parsed[1] == "--"
    assert parsed[-1] == "/f1unleashed/docker-entrypoint.sh"
