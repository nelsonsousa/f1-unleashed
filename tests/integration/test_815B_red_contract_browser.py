import unittest

from tests import _b815_support as b
from tests.integration import _b815_browser as bb
from tests.integration.test_815B_smoke_browser import drive_race_page_with_a_loaded_map

CONTRACT = b.load_json("namespace_contract.json")
MEMBERS = CONTRACT["members"]
COLUMN0 = b.load_json("column0_names.json")
LIBRARY = {"PositionSwap", "CornerLabelLayout", "AacFmp4"}
TRIMMED_KEYS = {"teamRadioAutoplay", "alerts"}
PAGE_SCRIPTS = {
    "session": ["base", "settings", "map_status"],
    "home": ["home", "settings"],
}

BUILTIN_KEYS_JS = """() => {
    const frame = document.createElement('iframe');
    document.body.appendChild(frame);
    const builtin = new Set(Object.getOwnPropertyNames(frame.contentWindow));
    frame.remove();
    return Object.getOwnPropertyNames(window).filter((k) => !builtin.has(k));
}"""

FULL = {
    "debug": True, "_cacheDir": "/sentinel/cache/dir", "teamRadioAutoplay": True,
    "alerts": {"favouriteDrivers": ["NOR"], "favouriteTeams": ["McLaren"]},
    "auth": {"expiryWarningHours": 12}, "endpoints": {"x": "https://sentinel-endpoint.invalid"},
}


def allowed_window_keys(kind):
    allowed = {"F1Unleashed"} | LIBRARY
    for script in PAGE_SCRIPTS[kind]:
        allowed |= set(COLUMN0[script])
    return allowed


class SessionPageNamespaceContract(bb.BrowserCase):
    def test_ac_b2_every_session_page_member_is_reachable_through_the_namespace(self):
        page = self.session(settings=dict(FULL))
        page.wait_for_timeout(500)
        self.assertEqual(page.evaluate("typeof window.F1Unleashed"), "object")
        wanted = CONTRACT["sessionPageOnly"] + CONTRACT["bothPages"]
        for old in wanted:
            with self.subTest(old=old):
                kind = page.evaluate("(n) => window.__f1reach(n)", MEMBERS[old])
                self.assertIsNotNone(kind, f"{old} not reachable under window.F1Unleashed as any of {MEMBERS[old]}")

    def test_ac_b2_the_late_audio_members_appear_only_after_the_first_audio_message(self):
        page = self.session()
        for old in CONTRACT["lateOnSessionPages"]:
            self.assertIsNone(page.evaluate("(n) => window.__f1reach(n)", MEMBERS[old]), old)
        self.push(page, bb.full_frame(), {"topic": "session:audio", "data": {"file": "c.aac", "start_utc": "2026-09-06T13:00:00Z",
                                                                             "offset_seconds": 0, "segments": []}})
        for old in CONTRACT["lateOnSessionPages"]:
            page.wait_for_function("(n) => window.__f1reach(n) !== null", arg=MEMBERS[old], timeout=4000)

    def test_ac_b1_session_pages_add_no_application_property_to_window_beyond_the_namespace_and_the_allowlist(self):
        page = self.session()
        drive_race_page_with_a_loaded_map(self, page)
        page.wait_for_timeout(300)
        extra = sorted(set(page.evaluate(BUILTIN_KEYS_JS)) - allowed_window_keys("session") - {"__ws", "__push", "__wsSent", "__errors", "__f1locate", "__f1reach", "__spies", "__f1spy", "__f1replace", "__f1has"})
        self.assertEqual(extra, [])

    def test_ac_b4_every_inline_handler_on_a_session_page_calls_the_namespace_and_resolves(self):
        page = self.session()
        exprs = [e.strip() for _a, e in self.discover(page)]
        self.assertGreaterEqual(len(exprs), 7)
        for expr in exprs:
            if expr.startswith("if ("):
                continue
            with self.subTest(expr=expr):
                self.assertTrue(expr.startswith("F1Unleashed."), expr)
                callee = bb.callee_of(expr)
                if bb.leaf_of(callee) != "applyAudioDelay":
                    self.assertEqual(self.resolve(page, callee), "function")

    def test_ac_b6_the_namespace_holds_the_stubbed_team_colours_and_the_session_config(self):
        page = self.session(colors={"byCarNumber": {"44": "#c3c3c3"}, "default": "#b2b2b2"})
        page.wait_for_timeout(300)
        self.assertEqual(page.evaluate("typeof window.F1Unleashed"), "object")
        self.assertEqual(page.evaluate("window.F1Unleashed.colors.team"), {"44": "#c3c3c3"})
        defaults = [page.evaluate("(k) => window.F1Unleashed.colors[k]", k) for k in ("default", "defaultCar", "defaultCarColor")]
        self.assertIn("#b2b2b2", defaults)
        self.assertEqual(page.evaluate("window.F1Unleashed.config.sessionType"), "race")
        self.assertIsInstance(page.evaluate("window.F1Unleashed.config.sessionId"), str)
        self.assertEqual(page.evaluate("typeof window.SESSION_CONFIG"), "undefined")

    def test_ac_b10_the_published_settings_are_the_trimmed_projection_and_the_old_global_is_gone(self):
        page = self.session(settings=dict(FULL))
        page.wait_for_function("window.F1Unleashed && window.F1Unleashed.settings && 'teamRadioAutoplay' in window.F1Unleashed.settings", timeout=4000)
        published = page.evaluate("window.F1Unleashed.settings")
        self.assertEqual(set(published), TRIMMED_KEYS)
        self.assertEqual(published["alerts"], {"favouriteDrivers": ["NOR"], "favouriteTeams": ["McLaren"]})
        self.assertEqual(page.evaluate("typeof window.F1_SETTINGS"), "undefined")
        self.assert_clean()

    def test_ac_b7_the_map_status_controller_initialised_so_base_loaded_before_the_components(self):
        page = self.session()
        self.assertEqual(page.evaluate("(n) => window.__f1reach(n)", MEMBERS["F1MapStatus"]), "object")
        self.assertEqual(page.evaluate("typeof window.F1MapStatus"), "undefined")

    def test_ac_b1_the_old_cross_module_global_objects_are_gone_from_window(self):
        page = self.session()
        for old in ("F1TrackMap", "F1Dashboard", "F1MapStatus", "F1_SETTINGS", "SESSION_CONFIG", "escapeHtml",
                    "toggleMute", "playTeamRadio", "f1audioAvailableNow", "telemetryToggleLap"):
            with self.subTest(old=old):
                self.assertEqual(page.evaluate(f"typeof window.{old}"), "undefined")


class HomePageNamespaceContract(bb.BrowserCase):
    def test_ac_b2_every_home_page_member_is_reachable_through_the_namespace(self):
        page = self.open("/", settings=dict(FULL))
        page.wait_for_selector(".gp-card")
        self.assertEqual(page.evaluate("typeof window.F1Unleashed"), "object")
        for old in CONTRACT["homePageOnly"] + CONTRACT["bothPages"]:
            with self.subTest(old=old):
                self.assertIsNotNone(page.evaluate("(n) => window.__f1reach(n)", MEMBERS[old]), old)

    def test_ac_b1_the_home_page_adds_no_application_property_to_window_beyond_the_namespace_and_the_frozen_script_globals(self):
        page = self.open("/", settings=dict(FULL))
        page.wait_for_selector(".gp-card")
        extra = sorted(set(page.evaluate(BUILTIN_KEYS_JS)) - allowed_window_keys("home") - {"__ws", "__push", "__wsSent", "__errors", "__f1locate", "__f1reach", "__spies", "__f1spy", "__f1replace", "__f1has"})
        self.assertEqual(extra, [])

    def test_ac_b4_every_inline_handler_on_the_home_page_calls_the_namespace_and_resolves(self):
        page = self.open("/")
        page.wait_for_selector(".gp-card")
        page.click("#loginBtn")
        page.wait_for_selector("#loginModal.active")
        page.evaluate("document.querySelector('#loginModal .close-btn').click()")
        page.click(".gp-card")
        page.wait_for_selector(".session-popover")
        exprs = [e.strip() for _a, e in self.discover(page)]
        self.assertGreaterEqual(len(exprs), 9)
        for expr in exprs:
            with self.subTest(expr=expr):
                self.assertTrue(expr.startswith("F1Unleashed."), expr)
                self.assertEqual(self.resolve(page, bb.callee_of(expr)), "function")

    def test_ac_b10_the_home_page_publishes_the_trimmed_settings_and_the_dialog_still_shows_every_row(self):
        page = self.open("/", settings=dict(FULL))
        page.wait_for_function("window.F1Unleashed && window.F1Unleashed.settings && 'teamRadioAutoplay' in window.F1Unleashed.settings", timeout=4000)
        self.assertEqual(set(page.evaluate("window.F1Unleashed.settings")), TRIMMED_KEYS)
        page.click("footer.page-footer button.open-settings")
        page.wait_for_selector("#settingsBody [data-key]")
        self.assertEqual(page.input_value('#settingsBody [data-key="auth.expiryWarningHours"]'), "12")
        self.assertTrue(page.is_checked('#settingsBody [data-key="debug"]'))
        self.assertEqual(page.evaluate("typeof window.F1_SETTINGS"), "undefined")

    def test_ac_b12_a_failed_refetch_when_the_dialog_opens_keeps_the_last_good_published_value(self):
        state = {"calls": 0}

        def flaky(route, parts, method, body):
            if method == "GET":
                state["calls"] += 1
                if state["calls"] > 1:
                    route.abort()
                    return
            import json
            route.fulfill(status=200, body=json.dumps(FULL), headers={"content-type": "application/json"})

        page = self.open("/", routes={"/api/v1/settings": flaky})
        page.wait_for_selector(".gp-card")
        page.wait_for_function("window.F1Unleashed && window.F1Unleashed.settings && 'teamRadioAutoplay' in window.F1Unleashed.settings", timeout=4000)
        page.click("footer.page-footer button.open-settings")
        page.wait_for_selector("#settingsBody [data-key]")
        self.assertGreaterEqual(state["calls"], 2)
        self.assertEqual(set(page.evaluate("window.F1Unleashed.settings")), TRIMMED_KEYS)
        self.assertTrue(page.is_checked('#settingsBody [data-key="debug"]'))
        self.assertEqual(page.input_value('#settingsBody [data-key="auth.expiryWarningHours"]'), "12")


if __name__ == "__main__":
    unittest.main()
