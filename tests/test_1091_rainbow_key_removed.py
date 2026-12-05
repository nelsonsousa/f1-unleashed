import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app import settings as settings_store

ROOT = Path(__file__).resolve().parent.parent


def test_defaults_json_has_no_rainbow_key():
    text = (ROOT / "app" / "defaults.json").read_text()
    assert "rainbow" not in text.lower()
    assert "rainbowAiApiKey" not in json.loads(text)
    assert "rainbowAiApiKey" not in settings_store.DEFAULTS


def test_settings_api_get_has_no_rainbow_fields():
    body = TestClient(app).get("/api/v1/settings").json()
    assert not [k for k in body if "rainbow" in k.lower()]


def test_settings_api_put_refuses_the_removed_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(settings_store, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(settings_store, "DATA_HOME", tmp_path)
    monkeypatch.setattr(settings_store, "_cache", None)
    client = TestClient(app)
    for key in ("rainbowAiApiKey", "rainbowAiApiKeySet"):
        r = client.put("/api/v1/settings", json={key: "x"})
        assert r.status_code == 400, key
        assert key in r.json()["detail"]
    assert not (tmp_path / "settings.json").exists()


def test_settings_dialog_source_has_no_rainbow_or_secret_field():
    text = (ROOT / "static" / "js" / "settings.js").read_text()
    assert "rainbow" not in text.lower()
    assert "'secret'" not in text


def html_help():
    return TestClient(app).get("/help").text


def test_help_page_credits_rainviewer_with_a_safe_new_tab_link():
    html = TestClient(app).get("/help").text
    assert "Rainbow" not in html
    assert "Radar" not in html or "RainViewer" in html
    m = re.search(r'<a [^>]*href="https://www\.rainviewer\.com"[^>]*>RainViewer</a>', html)
    assert m, "RainViewer link missing"
    assert 'target="_blank"' in m.group(0)
    assert "noopener" in m.group(0)
    assert re.search(r"[Ww]eather radar data is provided by <a", html)


def test_docs_and_readme_have_no_rainbow_mentions():
    for name in ("README.md", "DOCUMENTATION.md"):
        text = (ROOT / name).read_text()
        for line in text.splitlines():
            low = line.lower()
            if "rainbow" in low:
                assert "weather-radar api key is no longer exposed" in low, (name, line)



def test_help_page_carries_the_short_radar_attribution_line():
    assert "Radar: RainViewer" in html_help()


def _stored_key_env(tmp_path, monkeypatch):
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"rainbowAiApiKey": "SECRET-OLD-KEY", "rainbowAiApiKeySet": True,
                             "ntfy": {"webhookUrl": ""}}))
    monkeypatch.setattr(settings_store, "SETTINGS_FILE", f)
    monkeypatch.setattr(settings_store, "DATA_HOME", tmp_path)
    monkeypatch.setattr(settings_store, "_cache", None)
    return f


def test_a_stored_old_key_is_never_returned_by_get(tmp_path, monkeypatch):
    _stored_key_env(tmp_path, monkeypatch)
    resp = TestClient(app).get("/api/v1/settings")
    assert resp.status_code == 200
    assert "SECRET-OLD-KEY" not in resp.text
    body = resp.json()
    assert "rainbowAiApiKey" not in body
    assert "rainbowAiApiKeySet" not in body


def test_a_stored_old_key_is_never_returned_by_put(tmp_path, monkeypatch):
    _stored_key_env(tmp_path, monkeypatch)
    resp = TestClient(app).put("/api/v1/settings", json={"ntfy": {"webhookUrl": ""}})
    assert resp.status_code == 200
    assert "SECRET-OLD-KEY" not in resp.text
