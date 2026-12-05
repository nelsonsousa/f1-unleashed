"""814 a log leftovers."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
SKIP_DIRS = {".git", "venv", "node_modules", "__pycache__", ".pytest_cache", "test-output", "batch-out"}


def _clean_env(**extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("F1UNLEASHED_DATA_HOME", "F1UNLEASHED_LOG_HOME")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(extra)
    return env


@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    root = tmp_path_factory.mktemp("sandbox814")
    shutil.copytree(REPO_ROOT / "app", root / "app",
                    ignore=shutil.ignore_patterns("__pycache__", "static", "*.log"))
    return root


def _run(sandbox, code, env, cwd=None, timeout=300):
    env = dict(env)
    env["PYTHONPATH"] = str(sandbox)
    return subprocess.run([PY, "-c", code], cwd=str(cwd or sandbox), env=env,
                          capture_output=True, text=True, timeout=timeout)


def _files(root):
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            p = Path(dirpath) / name
            try:
                st = p.stat()
            except OSError:
                continue
            out[str(p.relative_to(root))] = (st.st_size, st.st_mtime_ns)
    return out


def test_log_home_defaults_to_log_folder_under_data_home(sandbox, tmp_path):
    data = tmp_path / "data"
    r = _run(sandbox, "from app import settings; print(settings.LOG_HOME)",
             _clean_env(F1UNLEASHED_DATA_HOME=str(data)))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(data / "log")


def test_log_home_env_override_wins_over_data_home(sandbox, tmp_path):
    logs = tmp_path / "elsewhere"
    r = _run(sandbox, "from app import settings; print(settings.LOG_HOME)",
             _clean_env(F1UNLEASHED_DATA_HOME=str(tmp_path / "data"), F1UNLEASHED_LOG_HOME=str(logs)))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(logs)


def test_app_log_handler_lands_in_default_log_home(sandbox, tmp_path):
    data = tmp_path / "data"
    code = ("from app.logging_config import setup_logging; import logging, json;"
            "root = setup_logging();"
            "print(json.dumps([h.baseFilename for h in root.handlers if hasattr(h, 'baseFilename')]))")
    r = _run(sandbox, code, _clean_env(F1UNLEASHED_DATA_HOME=str(data)))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == '["%s"]' % (data / "log" / "app.log")


def test_app_log_handler_lands_in_overridden_log_home(sandbox, tmp_path):
    logs = tmp_path / "y"
    code = ("from app.logging_config import setup_logging; import json;"
            "root = setup_logging();"
            "print(json.dumps([h.baseFilename for h in root.handlers if hasattr(h, 'baseFilename')]))")
    r = _run(sandbox, code, _clean_env(F1UNLEASHED_DATA_HOME=str(tmp_path / "d"), F1UNLEASHED_LOG_HOME=str(logs)))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == '["%s"]' % (logs / "app.log")


def test_start_script_writes_server_log_in_log_home_from_settings():
    text = (REPO_ROOT / "f1unleashed.sh").read_text()
    assert "settings.LOG_HOME" in text
    assert re.search(r'LOG_FILE="\$LOG_DIR/server\.log"', text)
    assert "./log" not in text and "$APP_DIR/log" not in text


def test_login_cli_log_lands_in_log_home_default(sandbox, tmp_path):
    data = tmp_path / "data"
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    code = ("from app.cli import login; login._setup_logging(); login.logger.info('probe814');"
            "[h.flush() for h in login.logger.handlers]")
    r = _run(sandbox, code, _clean_env(F1UNLEASHED_DATA_HOME=str(data)), cwd=cwd)
    assert r.returncode == 0, r.stderr
    assert (data / "log" / "login.log").is_file()
    assert "probe814" in (data / "log" / "login.log").read_text()


def test_login_cli_log_lands_in_overridden_log_home(sandbox, tmp_path):
    logs = tmp_path / "y"
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    code = ("from app.cli import login; login._setup_logging(); login.logger.info('probe814');"
            "[h.flush() for h in login.logger.handlers]")
    r = _run(sandbox, code, _clean_env(F1UNLEASHED_DATA_HOME=str(tmp_path / "d"),
                                       F1UNLEASHED_LOG_HOME=str(logs)), cwd=cwd)
    assert r.returncode == 0, r.stderr
    assert (logs / "login.log").is_file()


def test_login_cli_writes_nothing_under_working_directory(sandbox, tmp_path):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    code = ("from app.cli import login; login._setup_logging(); login.logger.info('probe814');"
            "[h.flush() for h in login.logger.handlers]")
    r = _run(sandbox, code, _clean_env(F1UNLEASHED_DATA_HOME=str(tmp_path / "d")), cwd=cwd)
    assert r.returncode == 0, r.stderr
    assert sorted(p.name for p in cwd.rglob("*")) == []


def test_login_cli_source_has_no_relative_log_dir():
    text = (REPO_ROOT / "app" / "cli" / "login.py").read_text()
    assert 'Path("./log")' not in text
    assert "'./log'" not in text and '"./log"' not in text


def test_login_cli_unwritable_log_home_still_logs_to_stdout(sandbox, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("file, not a directory")
    code = ("from app.cli import login; login._setup_logging(); login.logger.info('probe814')")
    r = _run(sandbox, code, _clean_env(F1UNLEASHED_DATA_HOME=str(tmp_path / "d"),
                                       F1UNLEASHED_LOG_HOME=str(blocker / "sub")))
    assert r.returncode == 0, r.stderr
    assert "probe814" in r.stdout


@pytest.fixture(scope="module")
def startup_run(tmp_path_factory):
    data = tmp_path_factory.mktemp("startup814")
    before = _files(REPO_ROOT)
    code = ("from fastapi.testclient import TestClient;"
            "from app.main import app;"
            "import time;"
            "c = TestClient(app).__enter__(); time.sleep(2); c.__exit__(None, None, None)")
    env = _clean_env(F1UNLEASHED_DATA_HOME=str(data),
                     F1UNLEASHED_ALLOWED_HOSTS="testserver", PYTHONPATH=str(REPO_ROOT))
    r = subprocess.run([PY, "-c", code], cwd=str(REPO_ROOT), env=env,
                       capture_output=True, text=True, timeout=900)
    after = _files(REPO_ROOT)
    return r, data, before, after


def test_startup_succeeds_for_the_snapshot_probe(startup_run):
    r, _, _, _ = startup_run
    assert r.returncode == 0, r.stderr[-2000:]


def test_import_and_startup_create_no_new_file_in_the_checkout(startup_run):
    _, _, before, after = startup_run
    new = sorted(set(after) - set(before))
    assert new == []


def test_import_and_startup_modify_no_log_file_in_the_checkout(startup_run):
    _, _, before, after = startup_run
    touched = sorted(p for p in before if p in after and before[p] != after[p]
                     and (p.endswith(".log") or p.startswith("log/") or "/log/" in p))
    assert touched == []


def test_startup_writes_app_log_into_data_home_log_folder(startup_run):
    _, data, _, _ = startup_run
    assert (data / "log" / "app.log").is_file()


def _dockerfile_lines():
    return (REPO_ROOT / "Dockerfile").read_text().splitlines()


def test_dockerfile_does_not_set_a_log_home_outside_the_data_home():
    text = (REPO_ROOT / "Dockerfile").read_text()
    for m in re.finditer(r"F1UNLEASHED_LOG_HOME\s*=\s*(\S+)", text):
        assert m.group(1).rstrip("\\").startswith("/f1unleashed-data"), m.group(0)


def test_dockerfile_does_not_mention_var_log_f1unleashed():
    assert "/var/log/f1unleashed" not in (REPO_ROOT / "Dockerfile").read_text()


def test_dockerfile_keeps_data_home_as_volume_and_env():
    text = (REPO_ROOT / "Dockerfile").read_text()
    assert "F1UNLEASHED_DATA_HOME=/f1unleashed-data" in text
    assert re.search(r'VOLUME\s*\["/f1unleashed-data"\]', text)


def test_dockerfile_carries_no_comment_lines():
    comments = [ln for ln in _dockerfile_lines() if ln.strip().startswith("#")]
    assert comments == []


def test_no_compose_or_docker_file_sets_a_log_path_outside_the_data_home():
    files = list(REPO_ROOT.glob("docker-compose*.yml")) + list(REPO_ROOT.glob("docker-compose*.yaml"))
    files += [p for p in (REPO_ROOT / "docker").rglob("*") if p.is_file()]
    files += [REPO_ROOT / "docker-entrypoint.sh", REPO_ROOT / "docker-run.sh", REPO_ROOT / "docker-run.ps1"]
    offenders = []
    for p in files:
        text = p.read_text(errors="ignore")
        if "/var/log/f1unleashed" in text:
            offenders.append(str(p.relative_to(REPO_ROOT)))
        for m in re.finditer(r"F1UNLEASHED_LOG_HOME\s*[=:]\s*(\S+)", text):
            val = m.group(1).strip("\"'")
            if val and not val.startswith(("/f1unleashed-data", "${", "$")):
                offenders.append("%s: %s" % (p.relative_to(REPO_ROOT), m.group(0)))
    assert offenders == []


def test_entrypoint_does_not_redirect_output_to_a_path_outside_the_data_home():
    text = (REPO_ROOT / "docker-entrypoint.sh").read_text()
    assert "/var/log" not in text


def test_server_log_is_not_an_unbounded_plain_redirect():
    sh = (REPO_ROOT / "f1unleashed.sh").read_text()
    cfg = (REPO_ROOT / "app" / "logging_config.py").read_text()
    plain_redirect = re.search(r'uvicorn[^\n]*>\s*"\$LOG_FILE"', sh) is not None
    bounded = (re.search(r"logrotate|rotate|truncate|maxsize|max_size", sh, re.I) is not None
               or "server.log" in cfg)
    assert (not plain_redirect) or bounded


def test_app_log_rotation_is_retained():
    cfg = (REPO_ROOT / "app" / "logging_config.py").read_text()
    assert "RotatingFileHandler" in cfg
    assert re.search(r"maxBytes\s*=\s*10_?000_?000", cfg)
    assert re.search(r"backupCount\s*=\s*5", cfg)


def _doc_text():
    return "\n".join((REPO_ROOT / n).read_text() for n in ("README.md", "DOCUMENTATION.md"))


def test_docs_name_the_log_home_variable_and_default_location():
    text = _doc_text()
    assert "F1UNLEASHED_LOG_HOME" in text
    assert re.search(r"F1UNLEASHED_DATA_HOME[/\\]log|<data home>/log|data home.{0,40}`?log`?", text, re.I)


def test_docs_name_the_three_log_files():
    text = _doc_text()
    for name in ("app.log", "server.log", "login.log"):
        assert name in text, name


def test_docs_state_the_rotation_policy():
    text = _doc_text() + (REPO_ROOT / "instance.env.example").read_text()
    assert re.search(r"rotat", text, re.I)
    assert re.search(r"10\s*MB", text, re.I)


def test_instance_env_example_documents_log_home_default_and_rotation():
    text = (REPO_ROOT / "instance.env.example").read_text()
    assert "F1UNLEASHED_LOG_HOME" in text
    assert re.search(r"F1UNLEASHED_DATA_HOME/log", text)
    assert re.search(r"rotat", text, re.I)


def test_docs_do_not_point_at_the_old_locations():
    text = _doc_text() + (REPO_ROOT / "instance.env.example").read_text()
    assert "/var/log/f1unleashed" not in text
    assert "./log/login.log" not in text


def test_gitignore_still_ignores_log_folder_and_log_files():
    lines = (REPO_ROOT / ".gitignore").read_text().splitlines()
    assert "log/" in lines
    assert "*.log" in lines
