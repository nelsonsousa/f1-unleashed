import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app import log_default, logging_config

ROOT = Path(__file__).resolve().parents[2]
NAMES = ["", "app", "uvicorn", "uvicorn.access", "uvicorn.error", "fastapi", "websockets",
         "aiohttp", "pdfminer"]
VERBOSE = 15


@pytest.fixture
def configure(monkeypatch):
    saved = [(logging.getLogger(n), logging.getLogger(n).level, list(logging.getLogger(n).handlers))
             for n in NAMES]

    def run(level):
        monkeypatch.setattr(logging_config, "LOG_LEVEL", level)
        return logging_config.setup_logging()

    yield run
    for log, level, handlers in saved:
        log.setLevel(level)
        log.handlers[:] = handlers


def effective(name):
    return logging.getLogger(name).getEffectiveLevel()


@pytest.mark.parametrize("raw,expected", [
    (None, (log_default.DEFAULT_LEVEL, False)), ("", (log_default.DEFAULT_LEVEL, False)),
    ("error", ("error", False)), ("Warning", ("warning", False)),
    ("normal", ("normal", False)), (" Verbose ", ("verbose", False)), ("DEBUG", ("debug", False)),
    ("loud", ("normal", True)),
])
def test_level_parsing_and_fallback(raw, expected):
    from app import log_levels
    assert log_levels.parse(raw) == expected


def test_level_numbers():
    from app import log_levels
    assert log_levels.LEVELS == {"error": 40, "warning": 30, "normal": 20, "verbose": 15, "debug": 10}
    assert log_levels.VERBOSE == VERBOSE
    assert logging.getLevelName(VERBOSE) == "VERBOSE"


@pytest.mark.parametrize("level,app,uvicorn,access,quiet,pdfminer,websockets", [
    (40, 40, 40, 30, 40, 40, 40),
    (30, 30, 30, 30, 30, 30, 30),
    (20, 20, 20, 30, 30, 30, 20),
    (15, 15, 20, 20, 30, 30, 20),
    (10, 10, 20, 20, 10, 30, 20),
])
def test_logger_levels_per_setting(configure, level, app, uvicorn, access, quiet, pdfminer, websockets):
    root = configure(level)
    assert [h.level for h in root.handlers] == [level, level]
    assert effective("app.processing.session") == app
    assert effective("uvicorn") == uvicorn
    assert effective("uvicorn.error") == uvicorn
    assert effective("uvicorn.access") == access
    assert effective("aiohttp.client") == quiet
    assert effective("pdfminer.psparser") == pdfminer
    assert effective("websockets.client") == websockets
    assert effective("urllib3.connectionpool") >= logging.INFO


def test_default_levels_leave_the_app_logger_inheriting_the_root(configure):
    configure(logging.INFO)
    assert logging.getLogger("app").level == logging.NOTSET


def _run(env, code):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("F1UNLEASHED_")}
    clean.update(env)
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=clean, capture_output=True,
                          text=True, timeout=60)


PROBE = ("import logging; from app.logging_config import setup_logging; setup_logging();"
         "log = logging.getLogger('app.probe'); log.debug('p-debug'); log.log(15, 'p-verbose');"
         "log.info('p-info'); log.warning('p-warning'); log.error('p-error');"
         "logging.getLogger('uvicorn.access').info('p-access')")


def _probes(tmp_path, value):
    env = {"F1UNLEASHED_DATA_HOME": str(tmp_path)}
    if value is not None:
        env["F1UNLEASHED_LOG_LEVEL"] = value
    result = _run(env, PROBE)
    assert result.returncode == 0, result.stderr
    return result.stdout


UNSET = {"warning": ["p-warning", "p-error"], "error": ["p-error"]}[log_default.DEFAULT_LEVEL]


@pytest.mark.parametrize("value,shown", [
    (None, UNSET),
    ("error", ["p-error"]),
    ("warning", ["p-warning", "p-error"]),
    ("normal", ["p-info", "p-warning", "p-error"]),
    ("verbose", ["p-verbose", "p-info", "p-warning", "p-error", "p-access"]),
    ("debug", ["p-debug", "p-verbose", "p-info", "p-warning", "p-error", "p-access"]),
])
def test_environment_variable_selects_what_is_written(tmp_path, value, shown):
    out = _probes(tmp_path, value)
    every = ["p-debug", "p-verbose", "p-info", "p-warning", "p-error", "p-access"]
    assert [p for p in every if p in out] == [p for p in every if p in shown]
    assert "p-info" not in out or "app.probe - INFO - p-info" in out


def test_unknown_value_is_normal_plus_one_warning_line(tmp_path):
    out = _probes(tmp_path, "loud")
    warnings = [line for line in out.splitlines() if "F1UNLEASHED_LOG_LEVEL" in line]
    assert len(warnings) == 1 and "WARNING" in warnings[0] and "loud" in warnings[0]
    assert "p-info" in out and "p-verbose" not in out


@pytest.mark.parametrize("env,expected", [
    ({}, log_default.DEFAULT_LEVEL),
    ({"F1UNLEASHED_LOG_LEVEL": "debug"}, "debug"),
    ({"F1UNLEASHED_LOG_LEVEL": "debug", "F1UNLEASHED_CLIENT_LOG_LEVEL": "error"}, "error"),
    ({"F1UNLEASHED_CLIENT_LOG_LEVEL": "verbose"}, "verbose"),
    ({"F1UNLEASHED_CLIENT_LOG_LEVEL": "loud"}, "normal"),
])
def test_client_level_falls_back_to_server_then_normal(tmp_path, env, expected):
    code = "from app import logging_config; print(logging_config.client_log_level())"
    result = _run({"F1UNLEASHED_DATA_HOME": str(tmp_path), **env}, code)
    assert result.stdout.strip() == expected, result.stderr


def test_the_tree_defaults_to_warning_and_the_app_cut_to_error():
    overlay = ROOT / "scripts/app_cut_overlay/app/log_default.py.overlay"
    if not overlay.exists():
        assert log_default.DEFAULT_LEVEL == "error"
        return
    assert log_default.DEFAULT_LEVEL == "warning"
    assert overlay.read_text() == 'DEFAULT_LEVEL = "error"\n'


REAL_LINES = """
import logging, time
from collections import Counter
from app.logging_config import setup_logging
setup_logging()
from app.processing.preprocessor import SessionPreProcessor
from app.processing.session import SessionEngine
session = SessionEngine.__new__(SessionEngine)
session._session_name = 'probe'
session._log_seek(12.0, 3, [('start', 0.0), ('resume', 0.1)])
pre = SessionPreProcessor.__new__(SessionPreProcessor)
pre._log_mark, pre._log_count, pre._message_count, pre._log_dropped = time.monotonic() - 2, 0, 10, 0
pre._log_debug = logging.getLogger('app.processing.preprocessor').isEnabledFor(logging.DEBUG)
pre._log_flushes, pre._log_rows, pre._output_buffer = Counter(), Counter(), []
pre._log_pipeline_summary()
logging.getLogger('uvicorn.access').info('GET /probe-access')
logging.getLogger('pdfminer.psparser').debug('pdfminer-debug')
logging.getLogger('pdfminer.psparser').info('pdfminer-info')
"""


@pytest.mark.parametrize("value,seek,access,summary", [
    (None, False, False, False),
    ("error", False, False, False),
    ("warning", False, False, False),
    ("normal", False, False, False),
    ("verbose", True, True, False),
    ("debug", True, True, True),
])
def test_seek_access_and_summary_lines_per_level(tmp_path, value, seek, access, summary):
    env = {"F1UNLEASHED_DATA_HOME": str(tmp_path)}
    if value is not None:
        env["F1UNLEASHED_LOG_LEVEL"] = value
    result = _run(env, REAL_LINES)
    assert result.returncode == 0, result.stderr
    assert ("Seek probe: target 12.000 s" in result.stdout) == seek
    assert ("GET /probe-access" in result.stdout) == access
    assert ("Pre-processing rate" in result.stdout) == summary
    assert "pdfminer-" not in result.stdout
