"""Host probe."""
import json
import os
import sys
import tempfile

os.environ["F1UNLEASHED_DATA_HOME"] = tempfile.mkdtemp()

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
results = []
for case in json.loads(sys.argv[1]):
    r = client.request(case["method"], case["path"], headers=case["headers"],
                       json=case.get("json"))
    results.append({"status": r.status_code,
                    "acao": r.headers.get("access-control-allow-origin")})
print("PROBE:" + json.dumps(results))
