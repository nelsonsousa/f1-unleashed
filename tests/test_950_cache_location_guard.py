"""950 cache location guard."""
import json

import pytest
from fastapi.testclient import TestClient

import app.routers.settings as settings_router
from app import config
from app import settings as settings_store
from app.main import app
from tests._settings_hardening_support import CACHE_URL, PICK_URL, Store

FOREIGN_ORIGINS = [
    "https://evil.example",
    "null",
    "https://localhost.evil.example",
    "http://localhost:1950/x",
    "http://user@localhost:1950",
]
OWN_ORIGINS = ["http://localhost:1951", "http://127.0.0.1:1988"]


@pytest.fixture
def store(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    return Store(data, monkeypatch)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def cache(tmp_path, monkeypatch):
    old = tmp_path / "old"
    (old / "sub").mkdir(parents=True)
    (old / "a.txt").write_text("a")
    (old / "sub" / "b.txt").write_text("b")
    monkeypatch.setattr(config, "CACHE_DIR", old)
    return old, tmp_path / "new"


def listing(root):
    if not root.exists():
        return None
    return sorted((str(p.relative_to(root)), p.read_bytes() if p.is_file() else None)
                  for p in root.rglob("*"))


def assert_untouched(store, cache, before):
    old, new = cache
    assert listing(old) == before["old"]
    assert not new.exists()
    assert before["settings"] == (store.file.read_bytes() if store.file.exists() else None)
    assert "cacheDir" not in (store.read() if store.file.exists() else {})


def snap(store, cache):
    old, _ = cache
    return {"old": listing(old),
            "settings": store.file.read_bytes() if store.file.exists() else None}


def body_for(cache, move=True):
    return {"path": str(cache[1]), "move": move}



def test_no_content_type_with_json_body_is_415_and_moves_nothing(client, store, cache):
    before = snap(store, cache)
    r = client.post(CACHE_URL, content=json.dumps(body_for(cache)).encode())
    assert "content-type" not in {k.lower() for k in r.request.headers}
    assert r.status_code == 415, r.text
    assert_untouched(store, cache, before)


def test_no_content_type_with_no_body_is_415(client, store, cache):
    before = snap(store, cache)
    r = client.post(CACHE_URL)
    assert r.status_code == 415, r.text
    assert_untouched(store, cache, before)


def test_no_content_type_never_calls_move_or_save(client, store, cache, monkeypatch):
    calls = []
    monkeypatch.setattr(settings_router, "_move_cache_contents",
                        lambda *a, **k: calls.append("move") or [])
    monkeypatch.setattr(settings_store, "save", lambda u: calls.append("save") or {})
    r = client.post(CACHE_URL, content=json.dumps(body_for(cache)).encode())
    assert r.status_code == 415, r.text
    assert calls == []



@pytest.mark.parametrize("ctype", [
    "text/plain",
    "application/x-www-form-urlencoded",
    "multipart/form-data; boundary=x",
])
def test_non_json_content_types_are_415_with_no_side_effect(client, store, cache, ctype):
    before = snap(store, cache)
    r = client.post(CACHE_URL, content=json.dumps(body_for(cache)).encode(),
                    headers={"content-type": ctype})
    assert r.status_code == 415, r.text
    assert_untouched(store, cache, before)



@pytest.mark.parametrize("ctype", ["application/json", "application/json; charset=utf-8"])
def test_json_content_types_are_accepted_and_behave_as_before(client, store, cache, ctype):
    old, new = cache
    r = client.post(CACHE_URL, content=json.dumps({"path": str(new), "move": True}).encode(),
                    headers={"content-type": ctype})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"cacheDir", "moved", "restartRequired"}
    assert body["cacheDir"] == str(new)
    assert body["restartRequired"] is True
    assert sorted(body["moved"]) == ["a.txt", "sub"]
    assert (new / "sub" / "b.txt").read_text() == "b"
    assert store.read()["cacheDir"] == str(new)


def test_json_request_via_json_kwarg_without_move_updates_pointer_only(client, store, cache):
    old, new = cache
    r = client.post(CACHE_URL, json={"path": str(new), "move": False})
    assert r.status_code == 200, r.text
    assert r.json()["moved"] == []
    assert (old / "a.txt").exists()
    assert store.read()["cacheDir"] == str(new)


def test_overlap_and_missing_path_still_400_with_json(client, store, cache):
    old, _ = cache
    assert client.post(CACHE_URL, json={"path": str(old / "inner")}).status_code == 400
    assert client.post(CACHE_URL, json={"move": False}).status_code == 400



@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_foreign_or_null_origin_is_403_even_with_json_and_moves_nothing(client, store, cache, origin):
    before = snap(store, cache)
    r = client.post(CACHE_URL, json=body_for(cache), headers={"origin": origin})
    assert r.status_code == 403, (origin, r.status_code, r.text)
    assert_untouched(store, cache, before)


@pytest.mark.parametrize("origin", OWN_ORIGINS)
def test_own_origin_is_allowed(client, store, cache, origin):
    r = client.post(CACHE_URL, json=body_for(cache), headers={"origin": origin})
    assert r.status_code == 200, (origin, r.text)


def test_no_origin_header_is_allowed(client, store, cache):
    r = client.post(CACHE_URL, json=body_for(cache))
    assert r.status_code == 200, r.text


def test_foreign_origin_with_a_wrong_content_type_is_still_refused(client, store, cache):
    before = snap(store, cache)
    r = client.post(CACHE_URL, content=json.dumps(body_for(cache)).encode(),
                    headers={"origin": "https://evil.example", "content-type": "text/plain"})
    assert r.status_code in (403, 415), r.text
    assert_untouched(store, cache, before)



@pytest.mark.parametrize("origin", ["https://evil.example", "null"])
def test_pick_folder_with_a_foreign_origin_is_403_and_never_opens_the_dialog(client, monkeypatch, origin):
    calls = []
    monkeypatch.setattr(settings_router, "_native_pick_folder",
                        lambda: calls.append(1) or "/x")
    r = client.post(PICK_URL, headers={"origin": origin})
    assert r.status_code == 403, (origin, r.status_code, r.text)
    assert calls == []


@pytest.mark.parametrize("headers", [{}, {"origin": "http://localhost:1950"}])
def test_pick_folder_without_origin_or_with_own_origin_behaves_as_before(client, monkeypatch, headers):
    calls = []
    monkeypatch.setattr(settings_router, "_native_pick_folder",
                        lambda: calls.append(1) or "/x")
    r = client.post(PICK_URL, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"path": "/x"}
    assert calls == [1]


def test_pick_folder_has_no_content_type_requirement(client, monkeypatch):
    monkeypatch.setattr(settings_router, "_native_pick_folder", lambda: "/x")
    r = client.post(PICK_URL, content=b"", headers={"content-type": "text/plain"})
    assert r.status_code == 200, r.text
