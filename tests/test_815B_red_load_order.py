import re
import unittest

from tests import _a815_support as s
from tests import _b815_support as b

SESSION_PAGES = ["/race", "/qualifying", "/practice"]
SHARED_AFTER_BOOTSTRAP = [
    "/static/js/utils/html_escape.js",
    "/static/js/utils/modal.js",
    "/static/js/base.js",
    "/static/js/components/metrics.js",
    "/static/js/lib/aac_fmp4.js",
    "/static/js/lib/position_swap.js",
    "/static/js/components/header.js",
    "/static/js/components/status_footer.js",
    "/static/js/components/player_help.js",
    "/static/js/settings.js",
    "/static/js/lib/corner_label_layout.js",
    "/static/js/lib/overlay_placement.js",
    "/static/js/lib/rain_droplets.js",
    "/static/js/components/map_status.js",
    "/static/js/components/tiles/track_map.js",
    "/static/js/components/tiles/weather_radar.js",
    "/static/js/components/tiles/race_control.js",
    "/static/js/components/tiles/standings.js",
    "/static/js/components/tiles/telemetry.js",
    "/static/js/components/tiles/pit_strategy.js",
]
HOME_AFTER_BOOTSTRAP = ["/static/js/utils/log.js", "/static/js/utils/html_escape.js", "/static/js/home.js", "/static/js/utils/modal.js",
                        "/static/js/settings.js"]
BOOTSTRAP_ASSIGNMENT = re.compile(r"window\.F1Unleashed\s*=|window\[\s*['\"]F1Unleashed['\"]\s*\]\s*=")


def script_elements(path):
    html = re.sub(r"<!--.*?-->", "", s.render_page(path), flags=re.S)
    out = []
    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S):
        src = re.search(r'\bsrc="([^"]+)"', m.group(1))
        out.append(("src", re.sub(r"\?v=\d+$", "", src.group(1))) if src else ("inline", m.group(2)))
    return out


def bootstrap_source(path, elements):
    for kind, value in elements:
        if kind == "src" and value != "/static/js/utils/html_escape.js":
            response = s.app_client().get(value)
            if response.status_code == 200 and BOOTSTRAP_ASSIGNMENT.search(response.text):
                return value, response.text
        if kind == "src" and value == "/static/js/utils/html_escape.js":
            break
    return None, None


class BootstrapLoadsFirstOnIndexAndBase(unittest.TestCase):
    def test_ac_b7_index_has_a_bootstrap_script_file_before_html_escape(self):
        elements = script_elements("/")
        src, text = bootstrap_source("/", elements)
        self.assertIsNotNone(src, "no script before html_escape.js on / assigns window.F1Unleashed")
        srcs = [v for k, v in elements if k == "src"]
        self.assertEqual(srcs, [src] + HOME_AFTER_BOOTSTRAP)

    def test_ac_b7_session_pages_have_the_bootstrap_first_then_the_inline_config_then_the_shared_order(self):
        for path in SESSION_PAGES:
            with self.subTest(path=path):
                elements = script_elements(path)
                src, text = bootstrap_source(path, elements)
                self.assertIsNotNone(src, f"no script before html_escape.js on {path} assigns window.F1Unleashed")
                self.assertEqual(elements[0], ("src", src))
                self.assertEqual(elements[1], ("src", "/static/js/utils/log.js"))
                self.assertEqual(elements[2][0], "inline")
                self.assertIn("sessionId:", elements[2][1])
                self.assertEqual([v for k, v in elements[3:]], SHARED_AFTER_BOOTSTRAP)

    def test_ac_b7_the_inline_config_publishes_on_the_namespace_not_on_window_session_config(self):
        elements = script_elements("/race")
        inline = [v for k, v in elements if k == "inline"]
        self.assertEqual(len(inline), 1)
        self.assertIn("F1Unleashed", inline[0])
        self.assertNotIn("window.SESSION_CONFIG", inline[0])
        self.assertRegex(inline[0], r'sessionId:\s*(null|"[^"]*")')
        self.assertRegex(inline[0], r'sessionType:\s*"[a-z]+"')

    def test_ac_b7_the_bootstrap_is_tiny_and_blocking(self):
        src, text = bootstrap_source("/race", script_elements("/race"))
        self.assertIsNotNone(src)
        self.assertLess(len(text), 4096)
        html = s.render_page("/race")
        tag = re.search(r'<script\b[^>]*src="%s[^"]*"[^>]*>' % re.escape(src), html)
        self.assertIsNotNone(tag)
        self.assertNotRegex(tag.group(0), r"\b(defer|async)\b")

    def test_ac_b7_the_help_page_still_has_no_scripts(self):
        self.assertEqual(script_elements("/help"), [])

    def test_ac_b7_the_bootstrap_reads_no_other_application_script_global(self):
        src, text = bootstrap_source("/race", script_elements("/race"))
        self.assertIsNotNone(src)
        code = b.code_only(text)
        for name in b.OLD_NAMES:
            self.assertNotRegex(code, r"(?<![\w$.])%s\b" % name, name)


if __name__ == "__main__":
    unittest.main()
