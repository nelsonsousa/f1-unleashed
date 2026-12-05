import re
import unittest

from tests import _a815_support as s
from tests import _b815_support as b

HANDLER = re.compile(r"\bon(?:click|input|change)\s*=\s*([\"'])(.*?)\1", re.S)
CALLEE = re.compile(r"([A-Za-z_$][\w$.]*)\s*\(")

HOME_HANDLERS = ["checkSignalrNow", "closeLoginModal", "handleLogin", "openCacheFolder", "refreshCache"]
SESSION_HANDLERS = ["applyAudioDelay", "handleVolumeChange", "seekLive", "syncSeek", "toggleMute", "togglePlayPause"]
GENERATED_HANDLERS = ["closeLoginModal", "deleteCachedEvent", "deleteCachedSession", "downloadAllSessions",
                      "downloadSession", "redownloadSession", "toggleEvent"]


def leaves(text):
    out = []
    for m in HANDLER.finditer(text):
        body = m.group(2).strip()
        if body.startswith("if ("):
            continue
        callee = CALLEE.search(body)
        out.append(callee.group(1).split(".")[-1] if callee else body)
    return sorted(out)


class InlineHandlerInventoryIsStable(unittest.TestCase):
    def test_home_page_renders_the_five_handlers_the_spec_lists(self):
        self.assertEqual(leaves(s.render_page("/")), HOME_HANDLERS)

    def test_session_pages_render_the_six_header_handlers_the_spec_lists(self):
        for path in ("/race", "/qualifying", "/practice"):
            with self.subTest(path=path):
                self.assertEqual(leaves(s.render_page(path)), SESSION_HANDLERS)

    def test_help_page_has_no_inline_handlers(self):
        self.assertEqual(leaves(s.render_page("/help")), [])

    def test_home_js_generates_exactly_the_seven_handlers_the_spec_lists(self):
        text = (b.STATIC_JS / "home.js").read_text(encoding="utf-8")
        self.assertEqual(leaves(text), GENERATED_HANDLERS)

    def test_the_close_button_handler_uses_only_history_and_location(self):
        html = s.read_template("components/header.html")
        close = [m.group(2) for m in HANDLER.finditer(html) if m.group(2).strip().startswith("if (")]
        self.assertEqual(len(close), 1)
        self.assertIn("window.history", close[0])
        self.assertIn("window.location.href = '/'", close[0])
        for name in b.OLD_NAMES:
            self.assertNotRegex(close[0], r"(?<![\w$.])%s\b" % name)

    def test_no_other_script_generates_inline_handlers(self):
        for path in b.app_js_files():
            if path.name == "home.js":
                continue
            with self.subTest(path=b.rel(path)):
                self.assertEqual(leaves(path.read_text(encoding="utf-8")), [])


class ServerRenderedSessionConfigContract(unittest.TestCase):
    def test_session_config_block_keeps_the_key_names_and_tojson_shapes_the_regression_test_matches(self):
        html = s.render_page("/race?year=2026&event=2026-09-06_Monza&session=Race")
        block = re.search(r"<script>(.*?sessionId:.*?)</script>", html, re.S)
        self.assertIsNotNone(block)
        self.assertRegex(block.group(1), r'sessionId:\s*(null|"[^"]*")')
        self.assertRegex(block.group(1), r'sessionType:\s*"[a-z]+"')
        self.assertRegex(block.group(1), r'sessionId:\s*"[^"]+"')

    def test_session_config_script_precedes_html_escape_and_base_in_the_unchanged_tree(self):
        html = re.sub(r"<!--.*?-->", "", s.render_page("/race"), flags=re.S)
        config = html.index("sessionId:")
        self.assertLess(config, html.index("js/utils/html_escape.js"))
        self.assertLess(html.index("js/utils/html_escape.js"), html.index("js/base.js"))

    def test_session_scripts_are_blocking_and_none_is_deferred_or_async(self):
        for path in ("/", "/race", "/qualifying", "/practice"):
            html = re.sub(r"<!--.*?-->", "", s.render_page(path), flags=re.S)
            for tag in re.findall(r"<script\b[^>]*>", html):
                with self.subTest(path=path, tag=tag):
                    self.assertNotRegex(tag, r"\b(defer|async|type=\"module\")\b")


class SettingsScriptIsLoadedLastOfTheSharedScripts(unittest.TestCase):
    def test_settings_js_follows_player_help_and_precedes_the_session_scripts(self):
        html = re.sub(r"<!--.*?-->", "", s.render_page("/race"), flags=re.S)
        order = [html.index(x) for x in ("components/player_help.js", "js/settings.js", "lib/corner_label_layout.js")]
        self.assertEqual(order, sorted(order))

    def test_home_page_loads_html_escape_then_home_then_settings(self):
        srcs = s.script_srcs(s.render_page("/"))
        self.assertEqual(srcs[-4:], ["/static/js/utils/html_escape.js", "/static/js/home.js",
                                     "/static/js/utils/modal.js", "/static/js/settings.js"])
        self.assertNotIn("/static/js/base.js", srcs)


if __name__ == "__main__":
    unittest.main()
