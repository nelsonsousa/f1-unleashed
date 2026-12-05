import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _run(env, code):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("F1UNLEASHED_")}
    clean.update(env)
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=clean, capture_output=True,
                          text=True, timeout=60, check=False)


@pytest.mark.parametrize("path", ["/", "/race", "/qualifying", "/practice"])
def test_pages_load_log_js_straight_after_namespace_with_the_default(tmp_path, path):
    code = ("import json, re; from fastapi.testclient import TestClient; from app.main import app;"
            f"html = TestClient(app, base_url='http://localhost').get('{path}').text;"
            "print('TAGS' + json.dumps(re.findall(r'<script src=\"([^\"?]+)[^\"]*\"([^>]*)>', html)))")
    result = _run({"F1UNLEASHED_DATA_HOME": str(tmp_path), "F1UNLEASHED_CLIENT_LOG_LEVEL": "verbose"}, code)
    lines = [line for line in result.stdout.splitlines() if line.startswith("TAGS")]
    assert lines, result.stderr
    tags = json.loads(lines[0][4:])
    assert [t[0] for t in tags[:2]] == ["/static/js/utils/namespace.js", "/static/js/utils/log.js"]
    assert 'data-level="verbose"' in tags[1][1]
