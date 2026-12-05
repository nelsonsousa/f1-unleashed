import json
import time
import unittest
from unittest import mock

from app import config
from app import settings as settings_store
from tests import _824_support as sup
from tests.integration import _b815_browser as bb

BEACON_PATH = "/api/v1/metrics/client"
HIDE_JS = """() => {
    Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true });
    Object.defineProperty(document, 'hidden', { value: true, configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
    window.dispatchEvent(new Event('pagehide'));
}"""
LONG_TASK_JS = "() => { const t = performance.now(); while (performance.now() - t < 160) {} }"


class BeaconBrowser(bb.BrowserCase):
    def setUp(self):
        self.clock = sup.FakeClock().start()
        self.addCleanup(self.clock.stop)

    def beacon_page(self, enabled):
        self.posts = []

        def handler(route, parts, method, body):
            if method == "POST":
                self.posts.append(body)
            route.fulfill(status=204, body="")

        page = self.session(settings={"metrics": {"clientBeacon": enabled}}, routes={BEACON_PATH: handler})
        self.push(page, bb.full_frame())
        page.wait_for_timeout(1200)
        return page

    def posts_now(self):
        return [r for r in self.requests if r[1].startswith(BEACON_PATH)]

    def wait_posts(self, page, count, ms=4000):
        deadline = time.monotonic() + ms / 1000
        while time.monotonic() < deadline:
            if len(self.posts_now()) >= count:
                break
            page.wait_for_timeout(100)
        return self.posts_now()

    def generate_activity_and_hide(self, page):
        page.evaluate(LONG_TASK_JS)
        page.wait_for_timeout(300)
        page.evaluate(HIDE_JS)


class BeaconOn(BeaconBrowser):
    def test_collector_is_present_and_the_page_is_clean(self):
        page = self.beacon_page(True)
        self.assertEqual(page.evaluate("typeof F1Unleashed.metrics"), "object")
        for name in ("start", "stop", "snapshot", "record"):
            self.assertEqual(page.evaluate(f"typeof F1Unleashed.metrics.{name}"), "function", name)
        self.assertEqual(page.evaluate("F1Unleashed.settings.metrics.clientBeacon"), True)
        self.assert_clean()

    def test_hiding_the_page_sends_exactly_one_post_with_a_body_the_real_endpoint_accepts(self):
        page = self.beacon_page(True)
        self.assertEqual(self.posts_now(), [], "a beacon was sent before any flush trigger")
        self.generate_activity_and_hide(page)
        sent = self.wait_posts(page, 1)
        page.wait_for_timeout(500)
        sent = self.posts_now()
        self.assertEqual(len(sent), 1, sent)
        method, path, body = sent[0]
        self.assertEqual(method, "POST")
        self.assertEqual(path, BEACON_PATH)
        self.assertIsInstance(body, dict)
        self.assertEqual(body["v"], 1)
        self.assertEqual(body["page"], "/race")
        self.assertIn(body["mode"], ("live", "replay"))
        self.assertGreater(body["frames"]["count"], 0)
        text = json.dumps(body)
        for bad in ("Monza", "session=", "year=", "Mozilla"):
            self.assertNotIn(bad, text)
        self.assert_clean()
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(settings_store, "DATA_HOME", root), \
                    mock.patch.object(settings_store, "SETTINGS_FILE", root / "settings.json"), \
                    mock.patch.object(settings_store, "_cache", None), \
                    mock.patch.object(config, "DATA_DIR", root, create=True):
                r = self.api.post(BEACON_PATH, content=json.dumps(body), headers={"content-type": "application/json"})
                self.assertEqual(r.status_code, 204, r.text)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and not list(root.rglob("client-*.jsonl")):
                    time.sleep(0.05)
                stored = [ln for f in root.rglob("client-*.jsonl") for ln in f.read_text().splitlines()]
                self.assertEqual(len(stored), 1)

    def test_pagehide_alone_also_flushes_the_partial_window(self):
        page = self.beacon_page(True)
        page.evaluate(LONG_TASK_JS)
        page.wait_for_timeout(300)
        page.evaluate("() => window.dispatchEvent(new Event('pagehide'))")
        self.wait_posts(page, 1)
        page.wait_for_timeout(300)
        self.assertEqual(len(self.posts_now()), 1)

    def test_home_and_help_pages_load_without_errors_or_missing_assets(self):
        for path in ("/help", "/"):
            with self.subTest(path=path):
                self.open(path, settings={"metrics": {"clientBeacon": True}}, routes={BEACON_PATH: lambda r, p, m, b: r.fulfill(status=204, body="")})
                self.assert_clean()

    def test_session_page_serves_the_collector_script_with_a_success_status(self):
        page = self.beacon_page(True)
        scripts = page.evaluate("[...document.scripts].map(s => s.src).filter(Boolean)")
        self.assertTrue(any("metrics" in s for s in scripts), scripts)
        self.assertEqual(self.bad_assets, [])


class BeaconOff(BeaconBrowser):
    def test_with_the_setting_off_no_post_is_made_even_after_hide_and_pagehide(self):
        page = self.beacon_page(False)
        self.assertEqual(page.evaluate("F1Unleashed.settings.metrics.clientBeacon"), False)
        self.assertEqual(page.evaluate("typeof F1Unleashed.metrics"), "object")
        self.generate_activity_and_hide(page)
        page.wait_for_timeout(1500)
        self.assertEqual(self.posts_now(), [])
        self.assert_clean()


if __name__ == "__main__":
    unittest.main()
