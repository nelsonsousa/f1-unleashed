"""Ct aq4 si9 unsafe id cached lookup and delete."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from fastapi.testclient import TestClient

from app.main import app
from app.services import livetiming_fetcher as fetcher_mod
from app.services.livetiming_fetcher import LiveTimingFetcher

EVENT = "2026-09-06_Monza"
UNSAFE = [
    f"2026_{EVENT}_ ..", f"2026_{EVENT}_..\t", f"2026_{EVENT}_ .", f"2026_{EVENT}_Ra\0ce",
    f"2026_{EVENT}_Ra\\ce", "²_x_Race", "２０２６_x_Race", "..", "2026/..", "2026/2026-09-06_Monza/ ..",
]


class UnsafeIdCachedLookupTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        race = self.root / "2026" / EVENT / "Race"
        race.mkdir(parents=True)
        (race / "live.jsonl").write_text("{}\n")
        self.race = race
        self.fetcher = LiveTimingFetcher(cache_dir=str(self.root))

    def test_find_cached_session_path_refuses_unsafe_ids(self):
        for sid in UNSAFE:
            with self.subTest(sid=sid):
                self.assertIsNone(self.fetcher.find_cached_session_path(sid))

    def test_valid_id_is_found_control(self):
        self.assertEqual(self.fetcher.find_cached_session_path(f"2026_{EVENT}_Race"), self.race)

    def test_delete_route_never_removes_a_directory_for_an_unsafe_id(self):
        client = TestClient(app, raise_server_exceptions=False)
        with mock.patch.object(fetcher_mod, "livetiming_fetcher", self.fetcher), \
             mock.patch("app.routers.livetiming.livetiming_fetcher", self.fetcher):
            for sid in UNSAFE:
                with self.subTest(sid=sid):
                    resp = client.delete("/api/v1/livetiming/cached/" + quote(sid, safe=""))
                    self.assertIn(resp.status_code, (404, 405), resp.text[:200])
        self.assertTrue(self.race.is_dir())
        self.assertTrue((self.root / "2026" / EVENT).is_dir())


if __name__ == "__main__":
    unittest.main()
