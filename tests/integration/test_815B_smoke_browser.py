import unittest

from tests import _b815_support as b
from tests.integration import _b815_browser as bb

CONTRACT = b.load_json("namespace_contract.json")["members"]

TEMPLATE_SESSION_LEAVES = ["applyAudioDelay", "handleVolumeChange", "seekLive", "syncSeek", "toggleMute", "togglePlayPause"]
TEMPLATE_HOME_LEAVES = ["closeLoginModal", "handleLogin", "openCacheFolder", "refreshCache"]
GENERATED_LEAVES = ["closeLoginModal", "deleteCachedEvent", "deleteCachedSession", "downloadAllSessions",
                    "downloadSession", "redownloadSession", "toggleEvent"]
AUDIO = {"topic": "session:audio", "data": {"file": "c.aac", "start_utc": "2026-09-06T13:00:00Z",
                                            "offset_seconds": 0, "segments": []}}
REQUEST_WAIT_MS = 10000


def wait_until(page, condition, timeout_ms=REQUEST_WAIT_MS):
    waited = 0
    while not condition() and waited < timeout_ms:
        page.wait_for_timeout(50)
        waited += 50
    return condition()


def names(old):
    return CONTRACT[old]


class HandlerCoverage:
    def __init__(self):
        self.expressions = set()

    def collect(self, case, page):
        for _attr, expr in case.discover(page):
            self.expressions.add(expr.strip())

    def leaves(self):
        out = set()
        for expr in self.expressions:
            callee = bb.callee_of(expr)
            if callee and callee != "if":
                out.add(bb.leaf_of(callee))
        return out


class SessionPageSmoke(bb.BrowserCase):
    def test_session_pages_load_without_errors_or_missing_assets(self):
        for kind in ("race", "qualifying", "practice"):
            with self.subTest(kind=kind):
                page = self.open(f"/{kind}?year={bb.YEAR}&event={bb.CACHE_KEY}&session=Race")
                page.wait_for_function("window.__ws && typeof window.__ws.onmessage === 'function'")
                self.push(page, bb.full_frame(sessionType=kind))
                page.wait_for_timeout(300)
                self.assert_clean()

    def test_help_page_and_home_page_load_without_errors_or_missing_assets(self):
        for path in ("/help", "/"):
            with self.subTest(path=path):
                self.open(path)
                self.assert_clean()

    def test_every_inline_handler_in_the_served_header_resolves_to_a_function_except_the_audio_delay_before_audio(self):
        page = self.session()
        found = self.discover(page)
        exprs = [e.strip() for _a, e in found if not e.strip().startswith("if (")]
        self.assertEqual(sorted(bb.leaf_of(bb.callee_of(e)) for e in exprs), TEMPLATE_SESSION_LEAVES)
        for expr in exprs:
            callee = bb.callee_of(expr)
            with self.subTest(callee=callee):
                kind = self.resolve(page, callee)
                if bb.leaf_of(callee) == "applyAudioDelay":
                    self.assertNotEqual(kind, "function")
                else:
                    self.assertEqual(kind, "function")

    def test_d9_apply_audio_delay_before_audio_throws_and_after_audio_it_runs_and_reformats_the_field(self):
        page = self.session()
        page.fill("#audioDelayInput", "1.5")
        page.dispatch_event("#audioDelayInput", "change")
        page.wait_for_timeout(200)
        self.assertEqual(len(self.errors), 1, self.errors)
        self.assertEqual(page.input_value("#audioDelayInput"), "1.5")
        self.errors.clear()
        self.push(page, bb.full_frame(), AUDIO)
        page.wait_for_function("(c) => { try { return typeof (new Function('return ' + c))() === 'function'; } catch (e) { return false; } }",
                               arg=self._apply_callee(page))
        page.fill("#audioDelayInput", "1.5")
        page.evaluate("document.activeElement.blur()")
        page.dispatch_event("#audioDelayInput", "change")
        page.wait_for_timeout(200)
        self.assertEqual(self.errors, [])
        self.assertIn(page.input_value("#audioDelayInput"), ("0.000", "1.500"))

    def _apply_callee(self, page):
        for _a, expr in self.discover(page):
            callee = bb.callee_of(expr.strip())
            if callee and bb.leaf_of(callee) == "applyAudioDelay":
                return callee
        self.fail("applyAudioDelay handler not found in the served header")

    def test_play_pause_button_and_space_send_play_then_pause_and_call_reset_audio_to_sync(self):
        page = self.session()
        self.push(page, bb.full_frame())
        page.wait_for_timeout(400)
        spy = self.spy(page, names("resetAudioToSync"), "() => undefined")
        self.clear_sent(page)
        page.click("#playPauseBtn")
        self.assertEqual(self.sent(page), [{"cmd": "play"}])
        page.keyboard.press(" ")
        self.assertEqual(self.sent(page), [{"cmd": "play"}, {"cmd": "play"}])
        self.push(page, {"topic": "state:status", "data": {"isPlaying": True, "speed": 1}})
        self.clear_sent(page)
        page.click("#playPauseBtn")
        page.keyboard.press(" ")
        self.assertEqual(self.sent(page), [{"cmd": "pause"}, {"cmd": "pause"}])
        self.assertEqual(len(self.spy_calls(page, spy)), 4)
        self.assert_clean()

    def test_go_live_button_seeks_to_the_duration_and_sync_button_seeks_to_its_marker(self):
        page = self.session()
        self.push(page, bb.full_frame(duration=900.0, offset=100.0))
        page.wait_for_selector("#syncBtn:not([disabled])")
        page.wait_for_timeout(400)
        self.clear_sent(page)
        page.dispatch_event("#goLiveBtn", "click")
        self.assertEqual(self.sent(page), [{"cmd": "seek", "offset": 900.0}])
        self.clear_sent(page)
        expected = page.evaluate("document.getElementById('syncBtn')._syncOffset")
        self.assertEqual(expected, 60)
        page.click("#syncBtn")
        self.assertEqual(self.sent(page), [{"cmd": "seek", "offset": expected}])
        self.assert_clean()

    def test_keyboard_enter_arrows_plus_and_minus(self):
        page = self.session()
        self.push(page, bb.full_frame(offset=100.0))
        page.wait_for_selector("#syncBtn:not([disabled])")
        page.wait_for_timeout(400)
        self.clear_sent(page)
        page.keyboard.press("Enter")
        self.assertEqual(self.sent(page), [{"cmd": "seek", "offset": 60}, {"cmd": "play"}])
        self.clear_sent(page)
        page.keyboard.press("ArrowRight")
        page.keyboard.press("ArrowLeft")
        page.keyboard.press("Shift+ArrowRight")
        page.keyboard.press("+")
        self.assertEqual([m["offset"] for m in self.sent(page)], [110.0, 90.0, 160.0, 101.0])
        self.clear_sent(page)
        page.keyboard.press("-")
        page.wait_for_timeout(300)
        self.assertEqual(self.sent(page), [{"cmd": "pause"}, {"cmd": "play"}])
        self.assert_clean()

    def test_mute_button_and_keyboard_m_toggle_the_muted_class_and_the_volume_slider_persists(self):
        page = self.session()
        muted = "document.getElementById('muteBtn').classList.contains('muted')"
        page.click("#muteBtn")
        base = page.evaluate(muted)
        page.keyboard.press("m")
        self.assertNotEqual(page.evaluate(muted), base)
        page.keyboard.press("M")
        self.assertEqual(page.evaluate(muted), base)
        page.keyboard.press("Control+m")
        self.assertEqual(page.evaluate(muted), base)
        page.keyboard.press("m")
        self.assertNotEqual(page.evaluate(muted), base)
        page.evaluate("""() => { const s = document.getElementById('volumeSlider'); s.value = '37'; s.dispatchEvent(new Event('input', { bubbles: true })); }""")
        self.assertEqual(page.evaluate("localStorage.getItem('audioVolume')"), "37")
        self.assert_clean()

    def test_footer_audio_light_follows_the_live_audio_availability_function(self):
        page = self.session()
        self.assertTrue(page.evaluate("(n) => window.__f1has(n)", names("f1audioAvailableNow")))
        self.push(page, bb.full_frame(audioInfo={"bitrateKbps": 128}))
        self.spy(page, names("f1audioAvailableNow"), "() => true")
        page.wait_for_function("document.getElementById('sfAudio').textContent === '128 kbps'", timeout=6000)
        self.assertIn("green", page.get_attribute("#sfAudioLight", "class"))
        self.spy(page, names("f1audioAvailableNow"), "() => false")
        page.wait_for_function("document.getElementById('sfAudio').textContent === '0 kbps'", timeout=6000)
        self.assertIn("grey", page.get_attribute("#sfAudioLight", "class"))
        self.assert_clean()

    def test_map_status_messages_appear_in_the_track_map_host(self):
        page = self.session()
        start = {"topic": "trackCircuit", "data": "Monza", "offset_ms": 0}
        drivers = {"topic": "driverList", "data": {"1": {"tla": "VER", "teamColour": "3671C6"}}, "offset_ms": 0}
        self.push(page, bb.full_frame(), {"topic": "trackMapBuild", "data": {"state": "building"}},
                  {"topic": "state:restore", "data": [start, drivers], "offset_ms": 5000},
                  {"topic": "state:restore-done", "data": {}},
                  {"topic": "state:clock", "data": {"offset": 5.0, "duration": 900.0}})
        page.wait_for_function(
            "() => { const h = document.querySelector('#trackMap'); const e = h && [...h.children].find((c) => c.classList.contains('map-status')); return !!e && !e.hidden && e.textContent.includes('being generated'); }")
        self.assert_clean()

    def test_player_help_opens_from_the_footer_link_and_closes_on_escape(self):
        page = self.session()
        page.click("#statusFooter .open-player-help")
        self.assertNotIn("hidden", (page.get_attribute("#playerHelpModal", "class") or "").split())
        page.keyboard.press("Escape")
        self.assertIn("hidden", (page.get_attribute("#playerHelpModal", "class") or "").split())
        self.assert_clean()


def drive_race_page_with_a_loaded_map(case, page):
    case.state["track"] = "svg"
    start = {"topic": "trackCircuit", "data": "Monza", "offset_ms": 0}
    drivers = {"topic": "driverList", "data": {"1": {"tla": "VER", "teamColour": "3671C6"}, "16": {"tla": "LEC", "teamColour": "E8002D"}}, "offset_ms": 0}
    rows = [{"topic": "livePosition:1", "data": {"x": 1, "y": 2, "dp": 10.0}, "offset_ms": 500},
            {"topic": "livePosition:1", "data": {"x": 1, "y": 2, "dp": 20.0}, "offset_ms": 1500}]
    case.push(page, bb.full_frame(), {"topic": "trackMapBuild", "data": {"state": "ready"}},
              {"topic": "state:restore", "data": [start, drivers], "offset_ms": 5000},
              {"topic": "state:restore-done", "data": {}},
              {"topic": "state:clock", "data": {"offset": 5.0, "duration": 900.0}},
              {"topic": "batch", "data": rows})
    case.push(page, {"topic": "trackGeometry", "data": {"url": bb.MAP_URL}})
    page.wait_for_function("document.querySelectorAll('#trackMap svg.track-base-layer').length === 1")
    case.state["meta"] = True
    case.push(page, {"topic": "trackMetadata", "data": {"url": bb.META_URL}})
    page.wait_for_function("document.querySelectorAll('#trackMap .car-marker').length >= 1")


class CrossModuleGuardsSmoke(bb.BrowserCase):
    def test_team_radio_play_and_stop_buttons_reach_the_player_through_the_guards(self):
        page = self.session()
        self.push(page, bb.full_frame(isPlaying=True))
        self.push(page, {"topic": "state:restore", "data": [
            {"topic": "teamRadio", "data": {"file": "clip1.mp3", "tla": "VER", "utc": "2026-09-06T13:01:00Z"}, "offset_ms": 100}],
            "offset_ms": 5000}, {"topic": "state:restore-done", "data": {}})
        page.wait_for_selector("#rcPaneRcm .rc-radio-play, #rcPaneRadio .rc-radio-play", state="attached")
        page.evaluate("document.querySelector('.rc-radio-play').click()")
        wait_until(page, lambda: any("/teamradio/" in p for (_m, p, _b) in self.requests))
        urls = [p for (_m, p, _b) in self.requests if "/teamradio/" in p]
        self.assertEqual(urls, [f"/api/v1/livetiming/teamradio/{self._sid(page)}/clip1.mp3"])
        spy = self.spy(page, names("stopTeamRadio"), "() => undefined")
        page.evaluate("document.querySelector('.rc-radio-stop').click()")
        self.assertEqual(len(self.spy_calls(page, spy)), 1)
        self.assert_clean()

    def _sid(self, page):
        return page.evaluate("(() => { const m = document.documentElement.innerHTML.match(/sessionId:\\s*\"([^\"]+)\"/); return m ? m[1] : null; })()")

    def _radio_requests(self):
        return [p for (_m, p, _b) in self.requests if "/teamradio/" in p and "auto.mp3" in p]

    def _settings_gets(self):
        return len([r for r in self.requests if r[1] == "/api/v1/settings" and r[0] == "GET"])

    def test_team_radio_autoplay_follows_the_published_setting(self):
        for autoplay in (True, False):
            with self.subTest(autoplay=autoplay):
                page = self.session(settings={"teamRadioAutoplay": autoplay, "audio": {"adaptiveBuffer": 3}})
                page.wait_for_function("window.F1Unleashed && window.F1Unleashed.settings && "
                                       "window.F1Unleashed.settings.teamRadioAutoplay === %s" % ("true" if autoplay else "false"),
                                       timeout=10000)
                self.push(page, bb.full_frame(isPlaying=True, speed=1))
                self.push(page, {"topic": "teamRadio", "data": {"file": "auto.mp3", "tla": "VER", "utc": "2026-09-06T13:01:00Z"}})
                if autoplay:
                    self.assertTrue(wait_until(page, lambda: len(self._radio_requests()) >= 1), self.requests)
                else:
                    before = self._settings_gets()
                    page.evaluate("fetch('/api/v1/settings')")
                    self.assertTrue(wait_until(page, lambda: self._settings_gets() > before), self.requests)
                    page.wait_for_timeout(100)
                self.assertEqual(len(self._radio_requests()), 1 if autoplay else 0, self.requests)
                self.assert_clean()

    def test_marker_click_focuses_the_dashboard_and_calls_the_dashboard_function(self):
        page = self.session()
        drive_race_page_with_a_loaded_map(self, page)
        spy = self.spy(page, ["focus"], None, allow_window=False)
        page.dispatch_event("#trackMap .car-marker", "click")
        self.assertEqual(self.spy_calls(page, spy), [["1"]])
        self.assertIn("dashboard-mode", page.get_attribute("#telemetryTile", "class").split())
        self.assert_clean()

    def test_dashboard_mounts_the_mini_map_and_moves_its_focus_through_the_track_map_functions(self):
        page = self.session()
        drive_race_page_with_a_loaded_map(self, page)
        page.wait_for_function("document.querySelectorAll('.dm-map-race .mini-pan svg').length >= 1")
        focus = self.spy(page, ["setMiniFocus"], None, allow_window=False)
        self.push(page, {"topic": "dashAutoSelect", "data": ["1", "16"]})
        page.click('#telemetryViewToggle [data-view="telemetry"]')
        page.click('#telemetryViewToggle [data-view="dashboard"]')
        page.wait_for_function("(i) => window.__spies[i].calls.length >= 1", arg=focus)
        self.assertIn(["16"], self.spy_calls(page, focus))
        self.assert_clean()

    def test_weather_tile_reaches_the_track_map_rain_droplets_and_the_compass_is_repositioned(self):
        page = self.session()
        drive_race_page_with_a_loaded_map(self, page)
        rain = self.spy(page, ["setTrackRain"], None, allow_window=False)
        compass = self.spy(page, ["repositionCompass"], None, allow_window=False)
        self.push(page, {"topic": "weatherData", "data": {"airTemp": 20, "trackTemp": 30, "humidity": 50, "pressure": 1000,
                                                          "windDirection": 90, "windSpeed": 2, "rain": 0}})
        track_rain = {"grid": [[None, 12], [30, None]], "n": 2, "m_per_px": 500, "center_raw": [0, 0],
                      "raw_units_per_meter": 0.1, "north_heading_deg": 0, "display_side": 400, "clip": [0, 0, 1, 1]}
        self.push(page, {"topic": "weatherTiles", "data": {"file": "tile1.png", "trackRain": track_rain}})
        page.wait_for_function("(i) => window.__spies[i].calls.some((c) => c[0] && c[0].n === 2)", arg=rain)
        page.evaluate("window.dispatchEvent(new Event('resize'))")
        page.wait_for_function("(i) => window.__spies[i].calls.length >= 1", arg=compass)
        self.assert_clean()

    def test_track_map_markers_use_the_stubbed_default_colour_and_standings_rows_use_team_colours(self):
        page = self.session(colors={"byCarNumber": {"44": "#c3c3c3"}, "default": "#b2b2b2"})
        drive_race_page_with_a_loaded_map(self, page)
        self.push(page, {"topic": "standings", "data": {"drivers": [{"num": "44", "position": 1}, {"num": "63", "position": 2}]}})
        page.wait_for_function("document.querySelectorAll('#driverList .driver-row').length >= 2")
        row_colours = page.evaluate("[...document.getElementById('driverList').innerHTML.matchAll(/--team-color:(#[0-9a-z]+)/g)].map((m) => m[1])")
        self.assertEqual(list(dict.fromkeys(row_colours)), ["#c3c3c3", "#b2b2b2"])
        fills = page.evaluate("[...document.querySelectorAll('#trackMap .car-marker circle')].map((c) => c.getAttribute('fill'))")
        self.assertEqual(set(fills), {"#b2b2b2"})
        self.assert_clean()


class HomePageSmoke(bb.BrowserCase):
    def setUp(self):
        self.coverage = HandlerCoverage()

    def wait_home_ready(self, page):
        page.wait_for_selector(".gp-card")
        page.wait_for_selector(".cache-event")

    def count(self, method, suffix):
        return [r for r in self.requests if r[0] == method and r[1].endswith(suffix)]

    def test_login_modal_opens_through_handle_login_and_closes_through_both_close_handlers(self):
        page = self.open("/")
        self.wait_home_ready(page)
        self.coverage.collect(self, page)
        page.click("#loginBtn")
        page.wait_for_selector("#loginModal.active")
        self.assertEqual(len(self.count("POST", "/auth/browser-login")), 1)
        self.coverage.collect(self, page)
        page.click("#loginModal .modal-actions button")
        page.wait_for_function("!document.getElementById('loginModal').classList.contains('active')")
        page.click("#loginBtn")
        page.wait_for_selector("#loginModal.active")
        page.click("#loginModal .close-btn")
        page.wait_for_function("!document.getElementById('loginModal').classList.contains('active')")
        self.assertIn("closeLoginModal", self.coverage.leaves())
        self.assert_clean()

    def test_refresh_and_open_folder_buttons_issue_their_requests(self):
        page = self.open("/")
        self.wait_home_ready(page)
        before = len(self.count("GET", "/livetiming/cached"))
        page.click("button.btn-secondary:text-is('Refresh')")
        wait_until(page, lambda: len(self.count("GET", "/livetiming/cached")) > before)
        self.assertEqual(len(self.count("GET", "/livetiming/cached")), before + 1)
        page.click("button.btn-secondary:text-is('Open folder')")
        wait_until(page, lambda: len(self.count("POST", "/livetiming/open-cache-folder")) >= 1)
        self.assertEqual(len(self.count("POST", "/livetiming/open-cache-folder")), 1)
        self.assert_clean()

    def test_event_card_opens_the_session_popover_and_every_popover_action_issues_its_request(self):
        page = self.open("/")
        self.wait_home_ready(page)
        page.click(".gp-card")
        page.wait_for_selector(".session-popover")
        self.coverage.collect(self, page)
        page.click(".session-popover button.ses-btn.download:not([disabled])")
        fetch_list = lambda: [r[2] for r in self.requests if r[0] == "POST" and r[1].endswith("/livetiming/fetch")]
        wait_until(page, lambda: len(fetch_list()) >= 1)
        fetches = fetch_list()
        self.assertEqual(fetches, [{"year": 2020, "meeting_name": "Italian Grand Prix", "session_type": "Practice 2"}])
        page.click(".session-popover-backdrop")
        page.wait_for_function("document.querySelectorAll('.session-popover').length === 0")
        page.click(".gp-card")
        page.wait_for_selector(".session-popover")
        page.click(".session-popover button.download-all")
        wait_until(page, lambda: len(fetch_list()) >= 2)
        fetches = fetch_list()
        self.assertGreaterEqual(len(fetches), 2)
        self.assertTrue(all(f["meeting_name"] == "Italian Grand Prix" and f["force"] is False for f in fetches[1:]))
        page.click(".session-popover-backdrop")
        page.wait_for_function("document.querySelectorAll('.session-popover').length === 0")
        page.click(".gp-card")
        page.wait_for_selector(".session-popover")
        page.click(".session-popover button.ses-redl")
        redl_list = lambda: [r for r in self.requests if r[0] == "POST" and r[1].endswith("/livetiming/fetch") and r[2].get("force") is True]
        wait_until(page, lambda: len(redl_list()) >= 1)
        page.wait_for_function("document.querySelectorAll('.session-popover').length === 0")
        redl = [r[2] for r in self.requests if r[0] == "POST" and r[1].endswith("/livetiming/fetch") and r[2].get("force") is True]
        self.assertEqual(len(redl), 1)
        self.assertEqual(page.locator(".session-popover").count(), 0)
        self.assertEqual(self.dialogs, [])
        self.assert_clean()

    def test_cache_panel_delete_buttons_confirm_and_issue_deletes(self):
        page = self.open("/")
        self.wait_home_ready(page)
        self.coverage.collect(self, page)
        page.click(".cache-li-del")
        page.wait_for_timeout(400)
        deletes = [r[1] for r in self.requests if r[0] == "DELETE"]
        self.assertEqual(len(deletes), 1)
        self.assertEqual(len(self.dialogs), 1)
        page.click(".cache-event-del")
        page.wait_for_timeout(500)
        deletes = [r[1] for r in self.requests if r[0] == "DELETE"]
        self.assertEqual(len(deletes), 3)
        self.assertEqual(len(self.dialogs), 2)
        self.assert_clean()

    def test_every_handler_discovered_on_the_home_page_resolves_and_the_set_is_the_expected_one(self):
        page = self.open("/")
        self.wait_home_ready(page)
        page.click("#loginBtn")
        page.wait_for_selector("#loginModal.active")
        page.click("#loginModal .modal-actions button")
        page.click(".gp-card")
        page.wait_for_selector(".session-popover")
        self.coverage.collect(self, page)
        for expr in sorted(self.coverage.expressions):
            callee = bb.callee_of(expr)
            if not callee or callee == "if":
                continue
            with self.subTest(callee=callee):
                self.assertEqual(self.resolve(page, callee), "function")
        self.assertEqual(sorted(self.coverage.leaves()),
                         sorted(set(TEMPLATE_HOME_LEAVES) | set(GENERATED_LEAVES)))
        self.assert_clean()


class SettingsDialogSmoke(bb.BrowserCase):
    FULL = {
        "debug": True, "_cacheDir": "/sentinel/cache/dir", "_dataHome": "/sentinel/data/home", "_port": 1815,
        "cacheDir": "/sentinel/cache/dir", "audio": {"practice": True, "qualifying": False, "race": True},
        "teamRadio": {"practice": False, "qualifying": True, "race": True},
        "keepFiles": {"practice": True, "qualifying": True, "race": False}, "teamRadioAutoplay": True,
        "ntfy": {"sessionLive": True, "preSession": False, "preSessionLeadMinutes": 45, "tokenExpiry": True, "repeat": False},
        "alerts": {"favouriteDrivers": ["NOR", "VER"], "favouriteTeams": ["McLaren"]},
        "auth": {"expiryWarningHours": 12, "expiryCheckIntervalSeconds": 1800},
        "scheduler": {"pollDefaultSeconds": 600},
    }

    def open_dialog(self, page):
        page.click("footer.page-footer button.open-settings")
        page.wait_for_selector("#settingsModal:not(.hidden)")
        page.wait_for_selector("#settingsBody [data-key]")

    def test_gear_opens_the_dialog_with_every_row_populated_from_the_full_settings(self):
        page = self.open("/", settings=dict(self.FULL))
        self.open_dialog(page)
        keys = page.evaluate("[...document.querySelectorAll('#settingsBody [data-key]')].map((e) => e.dataset.key)")
        self.assertEqual(len(keys), len(set(keys)))
        for key in ("debug", "teamRadioAutoplay", "auth.expiryWarningHours", "alerts.favouriteDrivers", "alerts.favouriteTeams",
                    "audio.race", "keepFiles.practice", "ntfy.repeat", "scheduler.pollDefaultSeconds"):
            self.assertIn(key, keys)
        self.assertTrue(page.is_checked('#settingsBody [data-key="debug"]'))
        self.assertEqual(page.input_value('#settingsBody [data-key="auth.expiryWarningHours"]'), "12")
        self.assertEqual(page.input_value('#settingsBody [data-key="alerts.favouriteDrivers"]'), "NOR, VER")
        self.assertEqual(page.input_value('#settingsBody [data-key="scheduler.pollDefaultSeconds"]'), "600")
        self.assert_clean()

    def test_save_sends_the_collected_body_and_a_reopen_shows_the_saved_value(self):
        page = self.open("/", settings=dict(self.FULL))
        self.open_dialog(page)
        page.fill('#settingsBody [data-key="auth.expiryWarningHours"]', "9")
        page.uncheck('#settingsBody [data-key="debug"]')
        page.click(".settings-save")
        page.wait_for_function("document.getElementById('settingsMsg').textContent === 'Saved.'")
        puts = [r for r in self.requests if r[0] == "PUT" and r[1] == "/api/v1/settings"]
        self.assertEqual(len(puts), 1)
        body = puts[0][2]
        self.assertEqual(body["auth"]["expiryWarningHours"], 9)
        self.assertIs(body["debug"], False)
        self.assertEqual(body["alerts"]["favouriteDrivers"], ["NOR", "VER"])
        page.wait_for_selector("#settingsModal.hidden", state="attached")
        self.open_dialog(page)
        self.assertEqual(page.input_value('#settingsBody [data-key="auth.expiryWarningHours"]'), "9")
        self.assertFalse(page.is_checked('#settingsBody [data-key="debug"]'))
        self.assert_clean()

    def test_session_page_has_no_gear_and_still_primes_the_settings_without_errors(self):
        page = self.session(settings=dict(self.FULL))
        self.assertEqual(page.locator(".open-settings").count(), 0)
        page.wait_for_timeout(300)
        self.assertTrue(any(r[0] == "GET" and r[1] == "/api/v1/settings" for r in self.requests))
        self.assert_clean()


class DetectorSelfTest(bb.BrowserCase):
    def test_a_handler_pointing_at_a_missing_namespace_member_is_reported_as_unresolved(self):
        def rewrite(html):
            return html.replace('onclick="F1Unleashed.playback.seekLive()"', 'onclick="F1Unleashed.playback.noSuchMember()"')

        page = self.open(f"/race{bb.SESSION_QUERY}", mutate_html=rewrite)
        exprs = [e.strip() for _a, e in self.discover(page)]
        self.assertIn("F1Unleashed.playback.noSuchMember()", exprs)
        self.assertNotEqual(self.resolve(page, "F1Unleashed.playback.noSuchMember"), "function")

    def test_a_handler_whose_namespace_exists_but_member_is_missing_is_reported_the_same_way(self):
        def rewrite(html):
            return html.replace('onclick="F1Unleashed.audio.toggleMute()"', 'onclick="F1Unleashed.audio.toggleMuteX()"')

        page = self.open(f"/race{bb.SESSION_QUERY}", mutate_html=rewrite)
        exprs = [e.strip() for _a, e in self.discover(page)]
        self.assertIn("F1Unleashed.audio.toggleMuteX()", exprs)
        self.assertNotEqual(self.resolve(page, "F1Unleashed.audio.toggleMuteX"), "function")

    def test_a_present_function_resolves_so_the_detector_is_not_always_negative(self):
        page = self.open(f"/race{bb.SESSION_QUERY}")
        self.assertEqual(self.resolve(page, "Math.max"), "function")


if __name__ == "__main__":
    unittest.main()
