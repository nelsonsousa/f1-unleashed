import re
import unittest

from tests import _a815_support as s

SESSION_SCRIPT_ORDER = [
    "/static/js/utils/namespace.js",
    "/static/js/utils/log.js",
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


class PageSnapshotsUnchangedByPhaseA(unittest.TestCase):
    def test_every_page_renders_with_status_200(self):
        for name, path in s.PAGES.items():
            with self.subTest(page=name):
                self.assertTrue(s.render_page(path))

    def test_rendered_html_matches_golden_snapshot_ignoring_comments_and_whitespace(self):
        for name, path in s.PAGES.items():
            with self.subTest(page=name):
                golden = (s.GOLDEN / f"{name}.html").read_text(encoding="utf-8")
                self.assertEqual(s.normalise(s.render_page(path)), golden)

    def test_rendering_is_deterministic_across_requests(self):
        for name, path in s.PAGES.items():
            with self.subTest(page=name):
                self.assertEqual(s.normalise(s.render_page(path)), s.normalise(s.render_page(path)))


class StatusFooterOnSessionPages(unittest.TestCase):
    def test_each_sf_id_and_status_footer_appear_exactly_once(self):
        for name in s.SESSION_PAGES:
            html = s.render_page(s.PAGES[name])
            for ident in s.SF_IDS + ["statusFooter"]:
                with self.subTest(page=name, ident=ident):
                    self.assertEqual(s.count_id(html, ident), 1)

    def test_help_link_appears_once_inside_status_footer(self):
        for name in s.SESSION_PAGES:
            html = s.render_page(s.PAGES[name])
            footer = re.search(r'<footer class="status-footer".*?</footer>', html, re.S)
            self.assertIsNotNone(footer, name)
            self.assertEqual(footer.group(0).count("open-player-help"), 1, name)
            self.assertEqual(html.count("open-player-help"), 1, name)

    def test_footer_sits_after_content_and_before_scripts(self):
        html = s.render_page("/race")
        self.assertLess(html.index('class="tile-grid"'), html.index('id="statusFooter"'))
        self.assertLess(html.index('id="statusFooter"'), html.index("F1Unleashed.config"))

    def test_home_and_help_pages_have_no_status_footer(self):
        for name in ("home", "help"):
            html = s.render_page(s.PAGES[name])
            with self.subTest(page=name):
                self.assertEqual(s.count_id(html, "statusFooter"), 0)
                self.assertEqual(s.count_id(html, "sfMode"), 0)

    def test_session_pages_have_no_page_footer(self):
        for name in s.SESSION_PAGES:
            self.assertNotIn("page-footer", s.render_page(s.PAGES[name]))


class PageFooterOnHome(unittest.TestCase):
    def setUp(self):
        self.html = s.render_page("/")

    def test_page_footer_appears_once(self):
        self.assertEqual(self.html.count('<footer class="page-footer">'), 1)

    def test_version_and_update_ids_appear_once(self):
        self.assertEqual(s.count_id(self.html, "appVersion"), 1)
        self.assertEqual(s.count_id(self.html, "updateAvailable"), 1)

    def test_settings_button_appears_once_inside_page_footer(self):
        footer = re.search(r'<footer class="page-footer">.*?</footer>', self.html, re.S).group(0)
        self.assertEqual(len(re.findall(r'<button class="open-settings footer-settings"', self.html)), 1)
        self.assertIn('class="open-settings footer-settings"', footer)

    def test_footer_help_link_and_legal_line_present(self):
        self.assertIn('class="footer-help" href="/help"', self.html)
        self.assertIn("footer-legal", self.html)

    def test_footer_follows_the_cache_panel_and_precedes_the_login_modal(self):
        self.assertLess(self.html.index('id="cachedList"'), self.html.index("page-footer"))
        self.assertLess(self.html.index("page-footer"), self.html.index('id="loginModal"'))


class PositionWarningAndTileClasses(unittest.TestCase):
    def test_position_warning_ids_are_absent_from_session_pages(self):
        for name in s.SESSION_PAGES:
            html = s.render_page(s.PAGES[name])
            for ident in s.POS_WARNING_IDS:
                with self.subTest(page=name, ident=ident):
                    self.assertEqual(s.count_id(html, ident), 0)

    def test_position_warning_markup_is_absent(self):
        html = s.render_page("/race")
        self.assertEqual(html.count("pos-warning"), 0)

    def test_tile_root_classes_on_session_pages(self):
        for name in s.SESSION_PAGES:
            html = s.render_page(s.PAGES[name])
            with self.subTest(page=name):
                self.assertEqual(len(re.findall(r'<div class="tile h-60">', html)), 2)
                self.assertEqual(len(re.findall(r'<div class="tile h-40"', html)), 2)
                self.assertIn('<div class="tile h-40" id="telemetryTile">', html)

    def test_body_class_follows_session_type(self):
        for name in s.SESSION_PAGES:
            self.assertIn(f'<body class="session-{name}">', s.render_page(s.PAGES[name]))


class SessionConfigAndScriptOrder(unittest.TestCase):
    def test_session_config_renders_null_session_id_and_session_type_string(self):
        for name in s.SESSION_PAGES:
            html = s.render_page(s.PAGES[name])
            with self.subTest(page=name):
                self.assertRegex(html, r"sessionId:\s*null")
                self.assertRegex(html, r'sessionType:\s*"%s"' % name)

    def test_script_order_on_session_pages(self):
        for name in s.SESSION_PAGES:
            with self.subTest(page=name):
                self.assertEqual(s.script_srcs(s.render_page(s.PAGES[name])), SESSION_SCRIPT_ORDER)

    def test_home_page_script_set_has_no_base_js(self):
        srcs = s.script_srcs(s.render_page("/"))
        self.assertIn("/static/js/utils/html_escape.js", srcs)
        self.assertNotIn("/static/js/base.js", srcs)
        self.assertLess(srcs.index("/static/js/utils/html_escape.js"), srcs.index("/static/js/home.js"))

    def test_inline_handlers_on_home_and_header_are_present(self):
        home = s.render_page("/")
        for call in ("handleLogin()", "refreshCache()", "openCacheFolder()", "closeLoginModal()"):
            self.assertIn(f'onclick="F1Unleashed.home.{call}"', home)
        race = s.render_page("/race")
        for call in ("syncSeek", "toggleMute", "handleVolumeChange", "applyAudioDelay", "togglePlayPause", "seekLive"):
            self.assertIn(call + "(", race)


if __name__ == "__main__":
    unittest.main()
