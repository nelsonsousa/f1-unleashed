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
WAIT_MS = 60000
SF_IDS = [
    "sfModeDot", "sfMode", "sfStreamLight", "sfRate", "sfMsgs", "sfCache",
    "sfAudioLight", "sfAudio", "sfDataBufLabel", "sfDataBuf", "sfAudioBuf",
    "sfDlDataVal", "sfDlAudioVal",
]
POS_IDS = ["trackPosWarning", "trackPosWarningMsg", "telePosWarning", "telePosWarningMsg"]
SESSION_PAGES = ["/race", "/qualifying", "/practice"]

FAKE_WS = """
window.__ws = null;
class FakeWebSocket {
    constructor(url) { this.url = url; this.readyState = 1; window.__ws = this; }
    send() {}
    close() { this.readyState = 3; }
}
FakeWebSocket.CONNECTING = 0; FakeWebSocket.OPEN = 1; FakeWebSocket.CLOSING = 2; FakeWebSocket.CLOSED = 3;
window.WebSocket = FakeWebSocket;
"""


def _chromium():
    return os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("chromium-browser")


def _required():
    return os.environ.get("F1_REQUIRE_BROWSER") == "1"


class Phase815ASmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None or _chromium() is None:
            if _required():
                raise AssertionError("playwright or chromium missing while F1_REQUIRE_BROWSER=1")
            raise unittest.SkipTest("playwright or chromium unavailable")
        cls.api = TestClient(app)
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(
            executable_path=_chromium(),
            args=["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server"])
        cls.addClassCleanup(cls.browser.close)

    def _open(self, path):
        def serve(route):
            parts = urlsplit(route.request.url)
            if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
                route.abort()
                return
            target = parts.path + (f"?{parts.query}" if parts.query else "")
            if target.startswith("/api/"):
                route.fulfill(status=200, body="{}", headers={"content-type": "application/json"})
                return
            resp = self.api.get(target)
            route.fulfill(status=resp.status_code, body=resp.content,
                          headers={"content-type": resp.headers.get("content-type", "text/html")})

        page = self.browser.new_page(viewport={"width": 1600, "height": 1000})
        self.addCleanup(page.close)
        page.set_default_timeout(WAIT_MS)
        page.set_default_navigation_timeout(WAIT_MS)
        self.errors = []
        self.bad_assets = []

        def on_response(resp):
            parts = urlsplit(resp.url)
            if (f"{parts.scheme}://{parts.netloc}" == ORIGIN and resp.status >= 400
                    and not parts.path.startswith("/api/")):
                self.bad_assets.append(f"{resp.status} {parts.path}")

        page.on("response", on_response)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("console", lambda m: self.errors.append(m.text)
                if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
        page.add_init_script(FAKE_WS)
        page.route("**/*", serve)
        page.goto(f"{ORIGIN}{path}", wait_until="load")
        return page

    def test_session_pages_load_without_errors_and_footer_ids_exist_once(self):
        for path in SESSION_PAGES:
            with self.subTest(path=path):
                page = self._open(path)
                for ident in SF_IDS + ["statusFooter"]:
                    self.assertEqual(page.locator(f"#{ident}").count(), 1, ident)
                for ident in POS_IDS:
                    self.assertEqual(page.locator(f"#{ident}").count(), 0, ident)
                self.assertEqual(page.locator("footer.page-footer").count(), 0)
                self.assertTrue(page.locator("#statusFooter").is_visible())
                self.assertEqual(self.errors + self.bad_assets, [])

    def test_footer_help_link_opens_player_help_and_escape_closes_it(self):
        page = self._open("/race")
        page.click("#statusFooter .open-player-help")
        self.assertFalse("hidden" in (page.get_attribute("#playerHelpModal", "class") or "").split())
        page.keyboard.press("Escape")
        self.assertTrue("hidden" in (page.get_attribute("#playerHelpModal", "class") or "").split())
        self.assertEqual(self.errors + self.bad_assets, [])

    def test_home_page_footer_shows_version_slot_and_settings_gear_opens_dialog(self):
        page = self._open("/")
        self.assertEqual(page.locator("footer.page-footer").count(), 1)
        self.assertEqual(page.locator("#appVersion").count(), 1)
        self.assertEqual(page.locator("#updateAvailable").count(), 1)
        self.assertEqual(page.locator("footer.page-footer button.open-settings").count(), 1)
        self.assertTrue(page.locator("footer.page-footer .footer-legal").is_visible())
        page.click("footer.page-footer button.open-settings")
        page.wait_for_selector("#settingsModal:not(.hidden)")
        self.assertEqual(self.errors + self.bad_assets, [])

    def test_help_page_loads_without_errors(self):
        page = self._open("/help")
        self.assertGreater(page.locator("article.help-content").count(), 0)
        self.assertEqual(self.errors + self.bad_assets, [])


if __name__ == "__main__":
    unittest.main()
