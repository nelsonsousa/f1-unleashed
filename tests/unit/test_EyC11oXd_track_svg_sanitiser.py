import re
import shutil
import unittest
from pathlib import Path

HOME_JS = Path(__file__).resolve().parents[2] / "static" / "js" / "home.js"
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")

SVG_NS = 'xmlns="http://www.w3.org/2000/svg"'


def _sanitiser_source():
    src = HOME_JS.read_text(encoding="utf-8")
    m = re.search(r"function sanitizeTrackSvg\([^)]*\)\s*\{[\s\S]*?\n\}", src)
    assert m, "sanitizeTrackSvg not found in home.js"
    return m.group(0)


try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipIf(sync_playwright is None or CHROMIUM is None, "chromium/playwright unavailable")
class TrackSvgSanitiserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._pw = sync_playwright().start()
        cls.addClassCleanup(cls._pw.stop)
        try:
            cls._browser = cls._pw.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        except Exception as error:
            raise unittest.SkipTest(f"chromium failed to launch: {str(error).splitlines()[0]}")
        cls.addClassCleanup(cls._browser.close)
        cls._page = cls._browser.new_page()
        cls._page.set_content("<html><body></body></html>")
        cls._page.evaluate("src => { window.sanitize = new Function(src + '; return sanitizeTrackSvg;')(); }",
                           _sanitiser_source())

    def run_sanitiser(self, text):
        return self._page.evaluate("t => window.sanitize(t)", text)

    def test_keeps_outline_paths_and_viewbox(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 10 20" width="10"><g class="track" transform="scale(1, -1)">'
            '<path class="track-outline" d="M 0 0 L 1 1"/></g></svg>')
        self.assertIn('viewBox="0 0 10 20"', out)
        self.assertIn('class="track-outline"', out)
        self.assertIn('d="M 0 0 L 1 1"', out)
        self.assertNotIn("width=", out)

    def test_drops_non_outline_paths_text_and_shapes(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1"><g><path class="marshall-sector-outline" d="M 0 0"/>'
            '<path class="track" d="M 0 0"/><text>T1</text><rect width="1" height="1"/>'
            '<circle r="1"/><path class="track-outline" d="M 1 1"/></g></svg>')
        self.assertEqual(out.count("<path"), 1)
        for bad in ("<text", "<rect", "<circle", "marshall"):
            self.assertNotIn(bad, out)

    def test_strips_script_elements_and_their_content(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1"><script>window.hacked=1</script>'
            '<g><script>window.hacked=2</script><path class="track-outline" d="M 0 0"/></g></svg>')
        self.assertNotIn("script", out)
        self.assertNotIn("hacked", out)

    def test_strips_event_handlers_and_unknown_attributes(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1" onload="window.hacked=1">'
            '<path class="track-outline" d="M 0 0" onclick="window.hacked=2" style="x" fill="red"/></svg>')
        for bad in ("onload", "onclick", "style", "fill", "hacked"):
            self.assertNotIn(bad, out)

    def test_drops_attribute_values_with_hostile_characters(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1"><path class="track-outline" d="M 0 0&quot; onmouseover=&quot;x"/></svg>')
        self.assertNotIn("onmouseover", out)
        self.assertNotIn(" d=", out)

    def test_drops_class_on_group_elements(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1"><g class="gp-card" transform="scale(1, -1)">'
            '<path class="track-outline" d="M 0 0"/></g></svg>')
        self.assertNotIn("gp-card", out)
        self.assertIn("<g transform=", out)
        self.assertIn('class="track-outline"', out)

    def test_keeps_only_the_known_class_on_outline_paths(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1"><path class="track-outline gp-card" d="M 0 0"/></svg>')
        self.assertIn('class="track-outline"', out)
        self.assertNotIn("gp-card", out)

    def test_rejects_hostile_viewbox(self):
        self.assertIsNone(self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1&quot; onload=&quot;x"><path class="track-outline" d="M 0 0"/></svg>'))

    def test_rejects_non_svg_root(self):
        self.assertIsNone(self.run_sanitiser('<html xmlns="http://www.w3.org/1999/xhtml"><body/></html>'))

    def test_rejects_malformed_xml(self):
        self.assertIsNone(self.run_sanitiser(f'<svg {SVG_NS} viewBox="0 0 1 1"><path'))

    def test_rejects_svg_without_outline_paths(self):
        self.assertIsNone(self.run_sanitiser(f'<svg {SVG_NS} viewBox="0 0 1 1"><path class="track" d="M 0 0"/></svg>'))

    def test_rejects_svg_in_wrong_namespace(self):
        self.assertIsNone(self.run_sanitiser('<svg viewBox="0 0 1 1"><path class="track-outline" d="M 0 0"/></svg>'))

    def test_output_inserted_as_html_executes_nothing(self):
        out = self.run_sanitiser(
            f'<svg {SVG_NS} viewBox="0 0 1 1" onload="window.hacked=1"><g onclick="window.hacked=1">'
            '<script>window.hacked=1</script><path class="track-outline" d="M 0 0"/></g></svg>')
        self._page.evaluate("h => { document.body.innerHTML = h; }", out)
        self.assertIsNone(self._page.evaluate("window.hacked"))
        self.assertEqual(self._page.evaluate("document.querySelectorAll('svg path').length"), 1)

    def test_real_generated_track_map_survives(self):
        sample = Path("/workspace/data/devData/cache/2026/2026-09-06_Monza/trackMap.svg")
        if not sample.exists():
            self.skipTest("sample trackMap.svg not available")
        out = self.run_sanitiser(sample.read_text(encoding="utf-8"))
        self.assertIsNotNone(out)
        self.assertGreaterEqual(out.count("<path"), 1)
        self.assertNotIn("<text", out)


if __name__ == "__main__":
    unittest.main()
