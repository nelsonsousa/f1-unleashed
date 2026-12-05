"""Ct aq4 si9 missing session message page."""
import os
import shutil
import unittest
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from app.main import app

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

ORIGIN = "http://f1.test"


def _chromium():
    return os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("chromium-browser")


@unittest.skipIf(sync_playwright is None, "playwright not installed")
@unittest.skipIf(_chromium() is None, "no chromium executable (set CHROMIUM_PATH)")
class MissingSessionMessageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = TestClient(app)
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        try:
            cls.browser = cls.pw.chromium.launch(
                executable_path=_chromium(),
                args=["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server"])
        except Exception as error:
            raise unittest.SkipTest(f"chromium failed to launch: {str(error).splitlines()[0]}")
        cls.addClassCleanup(cls.browser.close)

    def _serve(self, route):
        parts = urlsplit(route.request.url)
        if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
            route.abort()
            return
        target = parts.path + (f"?{parts.query}" if parts.query else "")
        resp = self.api.get(target)
        route.fulfill(status=resp.status_code, body=resp.content,
                      headers={"content-type": resp.headers.get("content-type", "text/html")})

    def _visible_text(self, path_and_query):
        page = self.browser.new_page()
        try:
            page.route("**/*", self._serve)
            page.goto(f"{ORIGIN}{path_and_query}", wait_until="load")
            page.wait_for_timeout(1500)
            return page.inner_text("body")
        finally:
            page.close()

    def test_old_session_param_url_shows_a_visible_no_session_message(self):
        text = self._visible_text("/race?session=2026_2026-09-06_Monza_Race&mode=live")
        self.assertRegex(text, r"(?i)no session")

    def test_bare_session_page_shows_a_visible_no_session_message(self):
        for page in ("practice", "qualifying", "race"):
            with self.subTest(page=page):
                self.assertRegex(self._visible_text(f"/{page}"), r"(?i)no session")

    def test_url_missing_the_session_part_shows_a_visible_no_session_message(self):
        text = self._visible_text("/practice?year=2026&event=2026-09-06_Monza")
        self.assertRegex(text, r"(?i)no session")

    def test_complete_url_does_not_show_the_no_session_message_control(self):
        text = self._visible_text("/race?year=2026&event=2026-09-06_Monza&session=Race&mode=live")
        self.assertNotRegex(text, r"(?i)no session")


if __name__ == "__main__":
    unittest.main()
