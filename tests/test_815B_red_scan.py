import re
import unittest

from tests import _b815_support as b

WINDOW_ASSIGN = re.compile(r"\bwindow\.([A-Za-z_$][\w$]*)\s*=(?!=)")
WINDOW_READ = re.compile(r"\bwindow\.(%s)\b" % "|".join(map(re.escape, b.OLD_NAMES)))
BARE_READ = {name: re.compile(r"(?<![\w$.])%s(?![\w$])(?!\s*:)" % re.escape(name)) for name in b.OLD_NAMES}
HANDLER_ATTR = re.compile(r"\bon(?:click|input|change|submit|keydown|keyup|keypress|focus|blur|mouseover|mouseout|load|error)\s*=\s*([\"'])(.*?)\1", re.S)
TEST_SUPPORT_FILES = [
    "tests/helpers/home_context.mjs",
    "tests/integration/audio_live_harness.py",
    "tests/integration/test_N61gH1N0_map_status_browser.py",
    "tests/integration/test_woQSZ2lL_audio_end_of_stream_browser.py",
    "tests/unit/test_EyC11oXd_home_tile_real_layout.py",
]
TEST_WINDOW_FORM = re.compile(r"\b(?:window|win|fakeWindow|w)\.(%s)\b" % "|".join(map(re.escape, b.OLD_NAMES)))
TEST_BARE_FORM = re.compile(
    r"(?<![\w$.])(messageBus|seekLive|togglePlayPause|seekToOffset|SESSION_CONFIG|F1_SETTINGS|TEAM_COLORS|DEFAULT_CAR_COLOR)(?![\w$])")
INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S)


def bare_hits(code):
    out = []
    for name, pattern in BARE_READ.items():
        if b.declares(code, name):
            continue
        for m in pattern.finditer(code):
            out.append((name, b.line_of(code, m.start())))
    return out


def _hits(pattern, text, path, label):
    return [f"{b.rel(path)}:{b.line_of(text, m.start())} {label}{m.group(1) if m.groups() else m.group(0)}" for m in pattern.finditer(text)]


class ScannerSanity(unittest.TestCase):
    def test_comments_and_strings_are_blanked_but_code_inside_template_expressions_is_kept(self):
        code = b.code_only("a = 1; // window.toggleMute = 1\nb = `x ${messageBus.on} y`; c = 'messageBus'; /* seekLive */ d = /seekLive/.test(e);")
        self.assertNotIn("toggleMute", code)
        self.assertNotIn("seekLive", code)
        self.assertEqual(len(re.findall(r"messageBus", code)), 1)


class ScannerRulesOnKnownSnippets(unittest.TestCase):
    def test_a_local_alias_of_the_namespace_bus_is_not_a_violation_but_a_bare_read_is(self):
        aliased = b.code_only("(function () {\n  const messageBus = window.F1Unleashed.messageBus;\n  messageBus.on('x', f);\n})();")
        self.assertEqual(bare_hits(aliased), [])
        bare = b.code_only("(function () {\n  messageBus.on('x', f);\n})();")
        self.assertEqual(bare_hits(bare), [("messageBus", 2)])

    def test_destructured_namespace_members_count_as_local_declarations(self):
        code = b.code_only("const { escapeHtml } = window.F1Unleashed.ui;\nescapeHtml(a);")
        self.assertEqual(bare_hits(code), [])

    def test_namespaced_calls_and_other_objects_properties_are_not_bare_reads(self):
        code = b.code_only("F1Unleashed.audio.toggleMute();\nother.messageBus.on(1);\nconst o = { toggleMute: 1 };")
        self.assertEqual(bare_hits(code), [])

    def test_window_form_reads_and_assignments_are_both_caught(self):
        code = b.code_only("window.toggleMute = f;\nif (window.F1TrackMap) {}")
        self.assertEqual([m.group(1) for m in WINDOW_ASSIGN.finditer(code)], ["toggleMute"])
        self.assertEqual([m.group(1) for m in WINDOW_READ.finditer(code)], ["toggleMute", "F1TrackMap"])
        self.assertEqual([m.group(1) for m in WINDOW_ASSIGN.finditer("window.F1Unleashed = {};")], ["F1Unleashed"])

    def test_handler_regex_reads_both_quoting_styles_and_ignores_property_assignments(self):
        found = [m.group(2) for m in HANDLER_ATTR.finditer("<a onclick=\"F1Unleashed.home.a(1)\"> <b onclick='F1Unleashed.home.b(\"x\")'> el.onclick = go;")]
        self.assertEqual(found, ["F1Unleashed.home.a(1)", "F1Unleashed.home.b(\"x\")"])


class NoOldWindowNameIsAssigned(unittest.TestCase):
    def test_ac_b1_only_the_allowlisted_names_are_assigned_on_window_in_static_js(self):
        violations = []
        for path in b.app_js_files():
            text = path.read_text(encoding="utf-8")
            code = b.code_only(text)
            for m in WINDOW_ASSIGN.finditer(code):
                if m.group(1) not in b.WINDOW_ALLOWLIST:
                    violations.append(f"{b.rel(path)}:{b.line_of(code, m.start())} window.{m.group(1)} =")
            for m in re.finditer(r"\bwindow\s*\[|Object\.assign\(\s*window\b|\bglobalThis\.[A-Za-z_$][\w$]*\s*=(?!=)", code):
                violations.append(f"{b.rel(path)}:{b.line_of(code, m.start())} indirect window write {m.group(0)}")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b1_templates_assign_only_the_allowlisted_names_on_window(self):
        violations = []
        for path in b.template_files():
            text = path.read_text(encoding="utf-8")
            for script in INLINE_SCRIPT.finditer(text):
                body = script.group(1)
                for m in WINDOW_ASSIGN.finditer(body):
                    if m.group(1) not in b.WINDOW_ALLOWLIST:
                        violations.append(f"{b.rel(path)} inline script: window.{m.group(1)} =")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b1_library_files_export_only_the_allowlisted_names(self):
        for name, export in (("aac_fmp4.js", "AacFmp4"), ("corner_label_layout.js", "CornerLabelLayout"), ("position_swap.js", "PositionSwap")):
            text = (b.STATIC_JS / "lib" / name).read_text(encoding="utf-8")
            self.assertIn(export, text, name)
            self.assertIn("module.exports", text, name)


class NoOldNameIsRead(unittest.TestCase):
    def test_ac_b3_no_static_js_file_reads_an_old_name_through_window(self):
        violations = []
        for path in b.app_js_files():
            code = b.code_only(path.read_text(encoding="utf-8"))
            violations += _hits(WINDOW_READ, code, path, "window.")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b3_no_static_js_file_reads_an_old_name_as_a_bare_identifier_it_does_not_declare_itself(self):
        violations = []
        for path in b.app_js_files():
            code = b.code_only(path.read_text(encoding="utf-8"))
            violations += [f"{b.rel(path)}:{line} bare {name}" for name, line in bare_hits(code)]
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b3_template_inline_scripts_and_handlers_read_no_old_name(self):
        violations = []
        for path in b.template_files():
            text = path.read_text(encoding="utf-8")
            for script in INLINE_SCRIPT.finditer(text):
                violations += _hits(WINDOW_READ, script.group(1), path, "inline window.")
            for m in HANDLER_ATTR.finditer(text):
                body = m.group(2).strip()
                if body.startswith(b.EXEMPT_HANDLER_PREFIXES):
                    continue
                for name, pattern in BARE_READ.items():
                    if pattern.search(body):
                        violations.append(f"{b.rel(path)}:{b.line_of(text, m.start())} handler reads {name}")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b14_the_devtools_script_uses_the_new_path(self):
        path = b.DEVTOOLS / "telemetryLapViewer.js"
        if not path.exists():
            self.skipTest(f"{path} not present in this checkout")
        text = path.read_text(encoding="utf-8")
        code = b.code_only(text)
        violations = [f"{b.rel(path)}:{b.line_of(code, m.start())} window.telemetryToggleLap" for m in re.finditer(r"window\.telemetryToggleLap", code)]
        if "F1Unleashed" not in text:
            violations.append(f"{b.rel(path)} never mentions F1Unleashed (the new path must be stated in the script)")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b14_documentation_uses_the_new_names_and_drops_the_stale_hooks(self):
        text = (b.ROOT / "DOCUMENTATION.md").read_text(encoding="utf-8")
        violations = []
        for name in ("audioSyncDebug", "skipAudioRelative"):
            if name in text:
                violations.append(f"DOCUMENTATION.md still mentions the nonexistent {name}")
        for m in re.finditer(r"(?<![\w$.])(messageBus)\.(on|emit|send)\(", text):
            violations.append(f"DOCUMENTATION.md:{b.line_of(text, m.start())} teaches bare {m.group(0)}")
        for m in WINDOW_READ.finditer(text):
            violations.append(f"DOCUMENTATION.md:{b.line_of(text, m.start())} window.{m.group(1)}")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b3_test_support_files_read_no_old_name(self):
        violations = []
        for rel in TEST_SUPPORT_FILES:
            path = b.ROOT / rel
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            violations += _hits(TEST_WINDOW_FORM, text, path, "window-form ")
            if path.suffix == ".py":
                violations += _hits(TEST_BARE_FORM, text, path, "bare ")
        self.assertEqual(violations, [], b.report(violations))


class InlineHandlersCallTheNamespace(unittest.TestCase):
    def _handlers(self):
        found = []
        for path in b.template_files() + b.app_js_files():
            text = path.read_text(encoding="utf-8")
            for m in HANDLER_ATTR.finditer(text):
                found.append((path, b.line_of(text, m.start()), m.group(1), m.group(2).strip()))
        return found

    def test_ac_b4_every_inline_handler_calls_an_expression_starting_with_the_namespace(self):
        found = self._handlers()
        self.assertGreaterEqual(len(found), 17)
        violations = [f"{b.rel(p)}:{line} {body[:70]}" for p, line, q, body in found
                      if not body.startswith("F1Unleashed.") and not body.startswith(b.EXEMPT_HANDLER_PREFIXES)]
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b4_the_handler_count_is_pinned(self):
        found = self._handlers()
        in_templates = [h for h in found if h[0].suffix == ".html"]
        generated = [h for h in found if h[0].suffix == ".js"]
        self.assertEqual(len(in_templates), 12)
        self.assertEqual(len(generated), 7)

    def test_ac_b4_handler_quoting_stays_valid_parentheses_balance_inside_every_handler(self):
        violations = []
        for p, line, q, body in self._handlers():
            if body.count("(") != body.count(")"):
                violations.append(f"{b.rel(p)}:{line} unbalanced {body[:70]}")
            if q in re.sub(r"\$\{.*?\}", "", body):
                violations.append(f"{b.rel(p)}:{line} {q} inside its own quotes")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b4_only_the_history_close_button_is_exempt(self):
        exempt = [h for h in self._handlers() if h[3].startswith(b.EXEMPT_HANDLER_PREFIXES)]
        self.assertEqual([b.rel(h[0]) for h in exempt], ["templates/components/header.html"])


class NonIifeScriptsGainNoGlobals(unittest.TestCase):
    def test_ac_b9_no_column_zero_name_is_added_to_the_four_non_iife_scripts(self):
        frozen = b.load_json("column0_names.json")
        violations = []
        for key, rel in b.NON_IIFE_SCRIPTS.items():
            actual = set(b.column0_names((b.ROOT / rel).read_text(encoding="utf-8")))
            for name in sorted(actual - set(frozen[key])):
                violations.append(f"{rel} gained a global: {name}")
        self.assertEqual(violations, [], b.report(violations))

    def test_ac_b9_frozen_sets_match_the_inventory_counts_and_settings_schema_stays_column_zero(self):
        frozen = b.load_json("column0_names.json")
        self.assertEqual({k: len(v) for k, v in frozen.items()}, {"base": 4, "home": 86, "settings": 21, "map_status": 9})
        self.assertIn("SETTINGS_SCHEMA", b.column0_names((b.ROOT / b.NON_IIFE_SCRIPTS["settings"]).read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
