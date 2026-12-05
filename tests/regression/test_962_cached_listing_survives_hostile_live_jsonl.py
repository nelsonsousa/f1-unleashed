import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import app.routers.livetiming as livetiming_router
from app.main import app
from app.services.livetiming_fetcher import LiveTimingFetcher

DEPTH = 100000
HUGE_INT = "1" * 5000
HOSTILE = {
    "huge_int": HUGE_INT,
    "deep_array": "[" * DEPTH + "]" * DEPTH,
    "deep_object": '{"a":' * DEPTH + "1" + "}" * DEPTH,
}
SI = {"Key": 11330, "Type": "Practice", "Name": "Practice 1",
      "Meeting": {"Name": "Malaysian Grand Prix", "Location": "Sepang"}}
GOOD_KEY = "2026_16_Sepang_Practice1"


def _env(topic, data):
    return json.dumps({"Type": topic, "DateTime": "2026-07-18T10:00:00.000Z", "Json": data})


def _fetcher(cache: Path) -> LiveTimingFetcher:
    f = LiveTimingFetcher.__new__(LiveTimingFetcher)
    f.cache_dir = cache
    return f


class CacheWithHostileSession(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp()) / "cache"
        self.event = self.cache / "2026" / "16_Sepang"
        self.good = self.event / "Practice1"
        self.good.mkdir(parents=True)
        (self.good / "live.jsonl").write_text(_env("SessionInfo", SI) + "\n")
        self.f = _fetcher(self.cache)

    def _add_corrupt(self, payload: str, name="Practice3") -> Path:
        bad = self.event / name
        bad.mkdir(parents=True)
        (bad / "live.jsonl").write_text(payload + "\n")
        return bad

    def _client(self) -> TestClient:
        return TestClient(app)

    def _patched_router(self):
        return mock.patch.object(livetiming_router, "livetiming_fetcher", self.f)


def _per_variant(cls, stem, make):
    for name, payload in HOSTILE.items():
        setattr(cls, "%s_%s" % (stem, name), make(name, payload))
    return cls


def _ac7a(name, payload):
    def test(self):
        bad = self._add_corrupt(payload, name="Corrupt_" + name)
        listing = {s["session"]: s for s in self.f.get_cached_sessions()}
        self.assertEqual(set(listing), {"Practice1", bad.name})
        self.assertEqual(listing["Practice1"]["meeting"], "Malaysian Grand Prix")
        corrupt = listing[bad.name]
        self.assertEqual((corrupt["meeting"], corrupt["session_type"]), ("", ""))
        self.assertIn("size_mb", corrupt)
        self.assertGreaterEqual(corrupt["size_mb"], 0)
        self.assertTrue(corrupt["modified"])
        self.assertEqual(corrupt["data_status"], "present")
    return test


def _ac7b(name, payload):
    def test(self):
        bad = self._add_corrupt(payload, name="Corrupt_" + name)
        with self._patched_router():
            r = self._client().get("/api/v1/livetiming/cached")
        self.assertEqual(r.status_code, 200)
        body = {s["session"]: s for s in r.json()}
        self.assertEqual(set(body), {"Practice1", bad.name})
        self.assertEqual(body["Practice1"]["meeting"], "Malaysian Grand Prix")
        self.assertEqual(body[bad.name]["meeting"], "")
    return test


class Ac7aListingIncludesCorruptSession(CacheWithHostileSession):
    pass


class Ac7bCachedEndpointReturns200(CacheWithHostileSession):
    pass


_per_variant(Ac7aListingIncludesCorruptSession, "test_get_cached_sessions_returns_both_sessions", _ac7a)
_per_variant(Ac7bCachedEndpointReturns200, "test_cached_endpoint_lists_both_sessions", _ac7b)


class Ac7cLegacyLayout(unittest.TestCase):
    def setUp(self):
        self.cache = Path(tempfile.mkdtemp()) / "cache"
        self.legacy = self.cache / "2026_Sepang_Practice1"
        self.legacy.mkdir(parents=True)
        self.f = _fetcher(self.cache)


def _ac7c_list(name, payload):
    def test(self):
        (self.legacy / "live.jsonl").write_text(payload + "\n")
        sessions = self.f.get_cached_sessions()
        self.assertEqual([s["name"] for s in sessions], [self.legacy.name])
        self.assertNotIn("meeting", sessions[0])
    return test


def _ac7c_http(name, payload):
    def test(self):
        (self.legacy / "live.jsonl").write_text(payload + "\n")
        with mock.patch.object(livetiming_router, "livetiming_fetcher", self.f):
            r = TestClient(app).get("/api/v1/livetiming/cached")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([s["name"] for s in r.json()], [self.legacy.name])
    return test


_per_variant(Ac7cLegacyLayout, "test_legacy_entry_is_listed_without_raising", _ac7c_list)
_per_variant(Ac7cLegacyLayout, "test_legacy_entry_returns_200_from_endpoint", _ac7c_http)


def _ac8_find(name, payload):
    def test(self):
        bad = self._add_corrupt(payload, name="Corrupt_" + name)
        found = self.f.find_cached_session_path("2026_16_Sepang_" + bad.name)
        self.assertEqual(found, bad)
    return test


def _ac8_delete(name, payload):
    def test(self):
        bad = self._add_corrupt(payload, name="Corrupt_" + name)
        with self._patched_router():
            r = self._client().delete("/api/v1/livetiming/cached/2026_16_Sepang_" + bad.name)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["success"])
        self.assertFalse(bad.exists())
        self.assertTrue(self.good.exists())
    return test


class Ac8LookupAndDeleteNotBlocked(CacheWithHostileSession):
    def test_find_cached_session_path_for_good_session_still_works_beside_corrupt_one(self):
        self._add_corrupt(HOSTILE["deep_array"])
        self.assertEqual(self.f.find_cached_session_path(GOOD_KEY), self.good)


_per_variant(Ac8LookupAndDeleteNotBlocked, "test_find_cached_session_path_returns_corrupt_session_directory", _ac8_find)
_per_variant(Ac8LookupAndDeleteNotBlocked, "test_delete_endpoint_removes_corrupt_session", _ac8_delete)


if __name__ == "__main__":
    unittest.main()
