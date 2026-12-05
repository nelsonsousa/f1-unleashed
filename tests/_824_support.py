import json
import time
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config
from app import settings as settings_store
from tests._settings_hardening_support import Store

URL = "/api/v1/metrics/client"
SETTINGS_URL = "/api/v1/settings"
MAX_BODY = 8192
CAP_BYTES = 50 * 1024 * 1024
WAIT_SECONDS = 3.0
SETTLE_SECONDS = 0.4

FULL_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
COOKIE_VALUE = "tracker-cookie-9f3a7c21"
SECRET_QUERY = "event=2026-09-06_Monza&session=Race"


def valid_record(**over):
    rec = {
        "v": 1,
        "pageId": "p-3kd82hfa91",
        "page": "/race",
        "mode": "replay",
        "sessionType": "race",
        "speed": 1,
        "ua": {"family": "chrome", "major": 130},
        "windowMs": 60000,
        "hiddenRatio": 0.0,
        "restoringRatio": 0.0,
        "breach": False,
        "longTasks": {"count": 4, "totalMs": 740, "maxMs": 300, "over100": 3, "over250": 2},
        "frames": {"count": 3600, "maxMs": 120, "buckets": [3500, 60, 30, 8, 2]},
        "flush": {"count": 3000, "maxMs": 22, "buckets": [2990, 8, 2, 0, 0],
                  "slowest": [{"id": "track_map", "ms": 12}, {"id": "telemetry", "ms": 7}, {"id": "standings", "ms": 3}]},
        "bus": {"messages": 5400, "maxHandlerMs": 9, "maxQueueAgeMs": 40, "buckets": [5390, 8, 2, 0, 0]},
        "seek": {"count": 1, "maxMs": 800, "lastMs": 800},
        "inputDelay": {"maxMs": 130, "over200": 0},
        "reconnects": {"count": 0, "disconnectedMs": 0},
        "heapBytes": 52000000,
    }
    rec.update(over)
    return rec


def record_without(*paths):
    rec = valid_record()
    for path in paths:
        cur = rec
        parts = path.split(".")
        for p in parts[:-1]:
            cur = cur[p]
        del cur[parts[-1]]
    return rec


def padded_body(total_bytes):
    raw = json.dumps(valid_record(), separators=(",", ":"))
    pad = total_bytes - len(raw.encode())
    assert pad >= 0
    return (raw + " " * pad).encode()


class Home:
    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path / "home"
        self.root.mkdir()
        self.store = Store(self.root, monkeypatch)
        monkeypatch.setattr(config, "DATA_DIR", self.root, raising=False)

    def files(self):
        return sorted(p for p in self.root.rglob("client-*.jsonl") if p.is_file())

    def lines(self):
        out = []
        for f in self.files():
            for ln in f.read_text().splitlines():
                if ln.strip():
                    out.append(ln)
        return out

    def records(self):
        return [json.loads(ln) for ln in self.lines()]

    def metrics_dir(self):
        return self.root / "metrics"

    def wait_for(self, count):
        deadline = time.monotonic() + WAIT_SECONDS
        while time.monotonic() < deadline:
            if len(self.lines()) >= count:
                break
            time.sleep(0.02)
        return self.lines()

    def assert_nothing_written(self):
        time.sleep(SETTLE_SECONDS)
        assert self.lines() == [], self.lines()


def day_file(root: Path, days_ago: int, size: int | None = None) -> Path:
    d = date.today() - timedelta(days=days_ago)
    p = root / "metrics" / f"client-{d.isoformat()}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(valid_record()) + "\n")
    if size is not None:
        with open(p, "r+b") as fh:
            fh.truncate(size)
    return p


_OFFSET = [0.0]


class FakeClock:
    def __init__(self):
        self._real_monotonic = time.monotonic
        self._real_time = time.time
        self._patches = []

    def start(self):
        from unittest import mock
        _OFFSET[0] += 300.0
        self._patches = [
            mock.patch.object(time, "monotonic", lambda: self._real_monotonic() + _OFFSET[0]),
            mock.patch.object(time, "time", lambda: self._real_time() + _OFFSET[0]),
        ]
        for p in self._patches:
            p.start()
        return self

    def advance(self, seconds):
        _OFFSET[0] += seconds

    def stop(self):
        for p in self._patches:
            p.stop()
        self._patches = []


@pytest.fixture(autouse=True)
def clock():
    c = FakeClock().start()
    yield c
    c.stop()


def uid():
    import uuid
    return "p-" + uuid.uuid4().hex[:12]


@pytest.fixture
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


@pytest.fixture
def client():
    from app.main import app
    return TestClient(app, raise_server_exceptions=False)


def post(client, body=None, *, raw=None, headers=None):
    hdrs = {"content-type": "application/json"}
    hdrs.update(headers or {})
    if raw is not None:
        return client.post(URL, content=raw, headers=hdrs)
    return client.post(URL, content=json.dumps(body if body is not None else valid_record()), headers=hdrs)


def set_beacon(client, value):
    r = client.put(SETTINGS_URL, json={"metrics": {"clientBeacon": value}})
    assert r.status_code == 200, r.text


def control(client, home):
    n = len(home.lines())
    r = post(client, valid_record(pageId=uid()))
    assert r.status_code == 204, (r.status_code, r.text)
    assert len(home.wait_for(n + 1)) == n + 1
    return home.lines()


def refused(client, home, status, body=None, *, raw=None, headers=None):
    before = control(client, home)
    r = post(client, body, raw=raw, headers=headers)
    assert r.status_code == status, (r.status_code, r.text)
    time.sleep(SETTLE_SECONDS)
    assert home.lines() == before, "a refused request wrote a line"
    return r
