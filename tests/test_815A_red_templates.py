import re
import unittest

from tests import _a815_support as s

STALE = "tomor" + "row"


def _scan_files():
    roots = [s.ROOT / "templates", s.ROOT / "static", s.ROOT / "app", s.ROOT / "tests"]
    singles = [s.ROOT / "DOCUMENTATION.md", s.ROOT / "README.md"]
    suffixes = {".html", ".js", ".mjs", ".css", ".py", ".md", ".json", ".txt", ".svg"}
    found = list(singles)
    for root in roots:
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix not in suffixes:
                continue
            if "__pycache__" in path.parts or "node_modules" in path.parts:
                continue
            if path.name.startswith("test_815A_") or path.name == "_a815_support.py":
                continue
            found.append(path)
    return found


class StaleProviderNameRemoved(unittest.TestCase):
    def test_ac_a2_no_case_insensitive_stale_provider_reference_remains(self):
        hits = []
        for path in _scan_files():
            if not path.exists():
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if STALE in line.lower():
                    hits.append(f"{path.relative_to(s.ROOT)}:{number}")
        self.assertEqual(hits, [])

    def test_ac_a2_scan_covers_the_known_template(self):
        self.assertIn(s.ROOT / "templates" / "components" / "tiles" / "track_map.html", _scan_files())


class StatusFooterIsAComponent(unittest.TestCase):
    def test_ac_a4_component_file_exists_with_all_sf_ids(self):
        path = s.ROOT / "templates" / "components" / "status_footer.html"
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="utf-8")
        for ident in s.SF_IDS + ["statusFooter"]:
            with self.subTest(ident=ident):
                self.assertEqual(s.count_id(text, ident), 1)

    def test_ac_a4_base_includes_component_and_holds_no_footer_markup(self):
        base = s.read_template("base.html")
        self.assertRegex(base, r"""\{%-?\s*include\s+["']components/status_footer\.html["']\s*-?%\}""")
        self.assertNotIn('class="status-footer"', base)
        self.assertNotIn("sfModeDot", base)
        self.assertNotIn("open-player-help", base)


class PageFooterIsAComponent(unittest.TestCase):
    def test_ac_a4_component_file_exists_with_footer_markup(self):
        path = s.ROOT / "templates" / "components" / "page_footer.html"
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="utf-8")
        self.assertIn('class="page-footer"', text)
        self.assertEqual(s.count_id(text, "appVersion"), 1)
        self.assertEqual(s.count_id(text, "updateAvailable"), 1)

    def test_ac_a4_index_includes_component_and_holds_no_footer_markup(self):
        index = s.read_template("index.html")
        self.assertRegex(index, r"""\{%-?\s*include\s+["']components/page_footer\.html["']\s*-?%\}""")
        self.assertNotIn('class="page-footer"', index)
        self.assertNotIn("footer-legal", index)
        self.assertNotIn('id="appVersion"', index)


class PositionWarningBannersAreRemoved(unittest.TestCase):
    def test_ac_a5_component_file_is_gone(self):
        self.assertFalse((s.ROOT / "templates" / "components" / "pos_warning.html").exists())

    def test_ac_a5_no_tile_includes_it(self):
        for rel in ("components/tiles/track_map.html", "components/tiles/telemetry.html"):
            with self.subTest(template=rel):
                self.assertNotIn("pos_warning", s.read_template(rel))

    def test_ac_a5_warning_svg_markup_exists_nowhere(self):
        total = 0
        for path in (s.ROOT / "templates").rglob("*.html"):
            total += path.read_text(encoding="utf-8").count("pos-warning-tri")
        self.assertEqual(total, 0)


def _default_pattern(source):
    if re.search(r"\{%\s*set\s+\w+\s*=\s*size_class\s*\|\s*default", source):
        return "set"
    if re.search(r"\{\{\s*size_class\s*\|\s*default", source):
        return "inline"
    if re.search(r"\{\{\s*size_class\s*\}\}", source):
        return "bare"
    return "none"


class TilePartialDefaultsAreUniform(unittest.TestCase):
    def test_ac_a6_all_four_partials_use_one_default_pattern_for_width(self):
        patterns = {name: _default_pattern(s.read_template(rel)) for name, rel in s.TILE_PARTIALS.items()}
        self.assertEqual(len(set(patterns.values())), 1, patterns)
        self.assertNotIn("none", patterns.values())

    def test_ac_a6_omitting_width_never_yields_a_trailing_space_class(self):
        for name, rel in s.TILE_PARTIALS.items():
            with self.subTest(partial=name):
                html = s.render_partial(rel)
                self.assertNotIn('class="tile "', html)
                cls = s.root_tile_class(html)
                self.assertEqual(cls, " ".join(cls.split()))
                self.assertGreater(len(cls.split()), 1)


class TemplateOnlyCommentsAreNotShipped(unittest.TestCase):
    SESSION_PHRASES = ["Single full-height row split into two columns", "Right column (33% w)",
                       "View toggle: the trace chart", "Auto-select toggle", "Show-all / hide-all driver toggle"]
    BASE_PHRASES = ["pako", "Settings dialog lives on the home page only"]

    def test_f7_f8_template_documentation_comments_absent_from_rendered_session_page(self):
        html = s.render_page("/race")
        for phrase in self.SESSION_PHRASES + self.BASE_PHRASES:
            with self.subTest(phrase=phrase):
                self.assertNotIn(phrase, html)

    def test_f8_dead_commented_out_script_tag_is_gone_from_base_source(self):
        self.assertNotIn("pako", s.read_template("base.html"))

    def test_f1_track_map_source_names_current_provider(self):
        text = s.read_template("components/tiles/track_map.html")
        self.assertIn("Rainviewer", text)
        self.assertNotIn("Rainbow", text)


if __name__ == "__main__":
    unittest.main()
