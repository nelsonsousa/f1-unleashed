import json
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

MANIFEST = Path(__file__).resolve().parent.parent / "static" / "manifest.json"


class ManifestStartUrl(unittest.TestCase):
    def test_start_url_resolves_to_a_served_page(self):
        start_url = json.loads(MANIFEST.read_text(encoding="utf-8"))["start_url"]
        r = TestClient(app).get(start_url)
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])

    def test_start_url_is_the_root_page(self):
        self.assertEqual(json.loads(MANIFEST.read_text(encoding="utf-8"))["start_url"], "/")
