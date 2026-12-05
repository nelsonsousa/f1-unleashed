"""N61g h1 n0 map status browser."""
import json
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
YEAR = 2026
CACHE_KEY = "2026-09-06_Monza"
TRACK_PREFIX = f"/api/v1/tracks/{YEAR}/{CACHE_KEY}/"
MAP_URL = TRACK_PREFIX + "map"
META_URL = TRACK_PREFIX + "metadata"
START = "2026-09-06T13:00:00+00:00"
WAIT_MS = 60000

GENERATING = "Track map is being generated, this may take some time"
NONE = "no map available"
CALIBRATING = "calibrating track map..."
REFRESH = "Track map is ready but calibration has not run. Refresh the page."
HOSTS = ["#trackMap", ".dm-map", "#telemetryChartWrapper", "#dashboardContainer"]

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 800">'
       '<g class="track"><path class="track-outline" d="M100 100 L900 100 L900 700 L100 700 Z"/>'
       '<path d="M100 100 L900 100 L900 700 L100 700 Z"/></g></svg>')
METADATA = {"centreline_points_pdf": [[100, 100], [900, 100], [900, 700], [100, 700]], "svg_to_meters": 1.0}

FAKE_WS = """
window.__wsSent = [];
window.__errors = [];
window.addEventListener('error', (e) => window.__errors.push(String(e.message)));
class FakeWebSocket {
    constructor(url) { this.url = url; this.readyState = 1; window.__ws = this; }
    send(text) { window.__wsSent.push(JSON.parse(text)); }
    close() { this.readyState = 3; }
}
FakeWebSocket.CONNECTING = 0; FakeWebSocket.OPEN = 1; FakeWebSocket.CLOSING = 2; FakeWebSocket.CLOSED = 3;
window.WebSocket = FakeWebSocket;
window.__push = (frame) => window.__ws.onmessage({ data: JSON.stringify(frame) });
"""

FAST_RETRY = """
const __st = window.setTimeout.bind(window);
window.setTimeout = (fn, ms, ...rest) => __st(fn, ms === 10000 ? 30 : ms, ...rest);
"""

STATUS_JS = """(hosts) => {
    const out = {};
    for (const sel of hosts) {
        const host = document.querySelector(sel);
        const el = host && [...host.children].find((c) => c.classList.contains('map-status'));
        out[sel] = el && !el.hidden ? el.textContent : null;
    }
    return out;
}"""


def _chromium():
    return os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("chromium-browser")


def _full(**extra):
    data = {"sessionType": "race", "isLive": False, "duration": 0, "offset": 0, "year": YEAR,
            "cacheKey": CACHE_KEY, "startTime": None, "endTime": None, "events": [], "isPlaying": False}
    data.update(extra)
    return {"topic": "state:full", "data": data}


def _build(state):
    return {"topic": "trackMapBuild", "data": {"state": state}}


def _restore(rows, offset_ms=1000):
    return {"topic": "state:restore", "data": rows, "offset_ms": offset_ms}


TRACK_CIRCUIT = {"topic": "trackCircuit", "data": "Monza", "offset_ms": 0}
RC_TEXT = "GREEN LIGHT - PIT EXIT OPEN"
DRIVERS = {"topic": "driverList", "data": {"1": {"tla": "VER", "teamColour": "3671C6"},
                                          "16": {"tla": "LEC", "teamColour": "E8002D"}}, "offset_ms": 0}
RC_ROW = {"topic": "raceControlMessage", "data": {"message": RC_TEXT, "timestamp": "2026-09-06T13:00:01Z"},
          "offset_ms": 500}


@unittest.skipIf(sync_playwright is None, "playwright not installed")
@unittest.skipIf(_chromium() is None, "no chromium executable (set CHROMIUM_PATH)")
class MapStatusInTheFourPlaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = TestClient(app)
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        try:
            cls.browser = cls.pw.chromium.launch(
                executable_path=_chromium(),
                args=["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server"])
        except Exception as error:
            raise unittest.SkipTest(f"chromium failed to launch: {str(error).splitlines()[0]}")
        cls.addClassCleanup(cls.browser.close)

    def _open(self, kind="race", map_plan=("building",), fast_retry=False):
        self.track_requests = []
        plan = list(map_plan)

        def track(route, path):
            self.track_requests.append(path)
            if path.endswith("/metadata"):
                if "svg" in plan[:1] or self._map_served:
                    route.fulfill(status=200, body=json.dumps(METADATA), headers={"content-type": "application/json"})
                else:
                    route.fulfill(status=404, body=json.dumps({"detail": "not built", "buildable": True}),
                                  headers={"content-type": "application/json"})
                return
            step = plan.pop(0) if len(plan) > 1 else plan[0]
            if step == "error":
                route.fulfill(status=500, body="boom")
            elif step == "abort":
                route.abort()
            elif step == "svg":
                self._map_served = True
                route.fulfill(status=200, body=SVG, headers={"content-type": "image/svg+xml"})
            else:
                route.fulfill(status=404, body=json.dumps({"detail": "x", "buildable": step == "building"}),
                              headers={"content-type": "application/json"})

        def serve(route):
            parts = urlsplit(route.request.url)
            if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
                route.abort()
                return
            if parts.path.startswith(TRACK_PREFIX):
                track(route, parts.path)
                return
            target = parts.path + (f"?{parts.query}" if parts.query else "")
            resp = self.api.get(target)
            route.fulfill(status=resp.status_code, body=resp.content,
                          headers={"content-type": resp.headers.get("content-type", "text/html")})

        self._map_served = False
        page = self.browser.new_page(viewport={"width": 1600, "height": 1000})
        self.addCleanup(page.close)
        page.set_default_timeout(WAIT_MS)
        page.set_default_navigation_timeout(WAIT_MS)
        self.page_errors = []
        page.on("pageerror", lambda e: self.page_errors.append(str(e)))
        page.on("console", lambda m: self.page_errors.append(m.text)
                if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
        page.add_init_script(FAKE_WS + (FAST_RETRY if fast_retry else ""))
        page.route("**/*", serve)
        session = {"race": "Race", "practice": "Practice1"}[kind]
        page.goto(f"{ORIGIN}/{kind}?year={YEAR}&event={CACHE_KEY}&session={session}", wait_until="load")
        page.wait_for_function("window.__ws && typeof window.__ws.onmessage === 'function'", timeout=WAIT_MS)
        return page

    def _push(self, page, *frames):
        for frame in frames:
            page.evaluate("(f) => window.__push(f)", frame)

    def _status(self, page):
        return page.evaluate(STATUS_JS, HOSTS)

    def _wait_all(self, page, text, timeout=WAIT_MS):
        expected = json.dumps(text)
        try:
            page.wait_for_function(
                f"(hosts) => ({STATUS_JS})(hosts) && Object.values(({STATUS_JS})(hosts)).every((t) => t === {expected})",
                arg=HOSTS, timeout=timeout)
        except Exception:
            pass
        self.assertEqual(self._status(page), {h: text for h in HOSTS})

    def _show_trace(self, page):
        page.click('#telemetryViewToggle [data-view="telemetry"]')

    def _assert_style_of_calibrating(self, page, sel):
        style = page.evaluate("""(sel) => {
            const host = document.querySelector(sel);
            const el = [...host.children].find((c) => c.classList.contains('map-status'));
            const cs = getComputedStyle(el);
            const r = el.getBoundingClientRect();
            return { position: cs.position, pe: cs.pointerEvents, bg: cs.backgroundColor, cls: el.className,
                     w: r.width, h: r.height, display: cs.display };
        }""", sel)
        self.assertEqual(style["position"], "absolute", sel)
        self.assertEqual(style["pe"], "none", sel)
        self.assertEqual(style["bg"], "rgba(64, 64, 64, 0.75)", sel)
        self.assertIn("calibrating", style["cls"].split(), sel)
        self.assertGreater(style["w"], 0, sel)
        self.assertGreater(style["h"], 0, sel)

    def _start_generating(self, page):
        self._push(page, _full(), _build("building"),
                   {"topic": "state:clock", "data": {"offset": 0, "duration": 12.5}},
                   {"topic": "state:stream-progress", "data": {"duration": 15.0, "buffered": 0}},
                   _full(startTime=START, duration=15.0, offset=1.0),
                   _restore([TRACK_CIRCUIT, DRIVERS, RC_ROW]),
                   {"topic": "state:restore-done", "data": {}},
                   {"topic": "state:clock", "data": {"offset": 1.25, "duration": 15.5}})

    def test_ac7_generating_message_in_all_four_places_race_with_the_calibrating_style(self):
        page = self._open("race", map_plan=("building",))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        self._push(page, {"topic": "state:status", "data": {"isPlaying": True, "speed": 1}})
        page.click(".dash-selbtn")
        page.wait_for_function("getComputedStyle(document.querySelector('.dm-map')).display !== 'none'", timeout=WAIT_MS)
        for sel in ("#trackMap", ".dm-map", "#dashboardContainer"):
            self._assert_style_of_calibrating(page, sel)
        self._wait_all(page, GENERATING)
        self._show_trace(page)
        self._assert_style_of_calibrating(page, "#telemetryChartWrapper")
        self.assertEqual(self.page_errors, [])

    def test_ac7_generating_message_in_all_four_places_non_race_mini_map(self):
        page = self._open("practice", map_plan=("building",))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        self.assertTrue(page.evaluate("!!document.querySelector('.dm-map .dm-map-cv')"))
        self._assert_style_of_calibrating(page, ".dm-map")
        self.assertEqual(self.page_errors, [])

    def test_ac6_ac8_widgets_without_the_map_render_and_nothing_is_blocked(self):
        page = self._open("race", map_plan=("building",))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        page.wait_for_function(f"document.body.innerText.includes({json.dumps(RC_TEXT)})", timeout=WAIT_MS)
        self.assertGreater(page.evaluate("F1Unleashed.messageBus.duration"), 0)
        self.assertEqual(page.evaluate("F1Unleashed.messageBus.duration"), 15.5)
        self.assertEqual(page.evaluate("document.querySelectorAll('[inert]').length"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('#trackBuildOverlay, #trackBuildContinue').length"), 0)
        self.assertEqual(page.evaluate(
            "[...document.scripts].filter((s) => s.src.includes('track_build_overlay')).length"), 0)
        uncovered = page.evaluate("""() => [...document.querySelectorAll('.tile')]
            .filter((t) => !t.querySelector('#trackMap') && !t.querySelector('#telemetryTile') && t.id !== 'telemetryTile')
            .map((t) => { const r = t.getBoundingClientRect();
                          const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                          return !!hit && t.contains(hit); })""")
        self.assertTrue(uncovered and all(uncovered), uncovered)
        hit = page.evaluate("""() => { const c = document.getElementById('sessionClock'); const r = c.getBoundingClientRect();
            const h = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            return !!h && (h === c || c.contains(h)); }""")
        self.assertTrue(hit)
        before = len(page.evaluate("window.__wsSent"))
        page.keyboard.press("Space")
        page.keyboard.press("ArrowRight")
        sent = page.evaluate("window.__wsSent")[before:]
        self.assertIn(sent[0]["cmd"], ("play", "pause"))
        self.assertEqual(sent[1]["cmd"], "seek")
        page.keyboard.press("Tab")
        self.assertNotEqual(page.evaluate("document.activeElement && document.activeElement.tagName"), "BODY")
        self.assertEqual(self.page_errors, [])

    def test_ac7_failed_build_shows_no_map_available(self):
        page = self._open("race", map_plan=("building",))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        self._push(page, _build("failed"))
        self._wait_all(page, NONE)
        self.assertEqual(page.evaluate("document.querySelectorAll('[inert]').length"), 0)

    def test_ac7_late_client_told_failed_on_connect_shows_no_map_available(self):
        page = self._open("race", map_plan=("building",))
        self._push(page, _build("failed"), _full(), _restore([TRACK_CIRCUIT]))
        self._wait_all(page, NONE)

    def test_ac7_idle_and_the_map_fetch_finds_none_shows_no_map_available(self):
        page = self._open("race", map_plan=("none",))
        self._push(page, _full(startTime=START, duration=5.0), _restore([TRACK_CIRCUIT]), _build("idle"))
        self._wait_all(page, NONE)

    def test_ac7_build_ends_without_a_map_shows_no_map_available_at_once(self):
        page = self._open("race", map_plan=("building", "none"))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        self._push(page, _build("idle"))
        self._wait_all(page, NONE, timeout=WAIT_MS)

    def test_review_s1_build_ends_and_the_map_fetch_errors_with_500_shows_no_map_available(self):
        page = self._open("race", map_plan=("building", "error"))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        self._push(page, _build("idle"))
        self._wait_all(page, NONE, timeout=WAIT_MS)

    def test_review_s1_build_ends_and_the_map_fetch_throws_shows_no_map_available(self):
        page = self._open("race", map_plan=("building", "abort"))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        self._push(page, _build("idle"))
        self._wait_all(page, NONE, timeout=WAIT_MS)

    def test_review_s2_marker_rows_before_the_map_and_metadata_draw_nothing_then_draw_once_loaded(self):
        page = self._open("race", map_plan=("building",))
        rows = [{"topic": "livePosition:1", "data": {"x": 1, "y": 2, "dp": 10.0}, "offset_ms": 500},
                {"topic": "livePosition:1", "data": {"x": 1, "y": 2, "dp": 20.0}, "offset_ms": 1500},
                {"topic": "liveTelemetry:1", "data": {"speed": 280}, "offset_ms": 500}]
        self._push(page, _full(startTime=START, duration=900.0, offset=5.0), _build("building"),
                   _restore([TRACK_CIRCUIT, DRIVERS], offset_ms=5000),
                   {"topic": "state:restore-done", "data": {}},
                   {"topic": "state:clock", "data": {"offset": 5.0, "duration": 900.0}},
                   {"topic": "batch", "data": rows})
        self._wait_all(page, None)
        page.wait_for_timeout(500)
        self.assertEqual(page.evaluate("document.querySelectorAll('.car-marker').length"), 0)
        self.assertEqual(page.evaluate("document.querySelectorAll('#trackMap svg').length"), 0)
        meta_ready = []

        def serve_map(route):
            path = urlsplit(route.request.url).path
            if path.endswith("/metadata"):
                if meta_ready:
                    route.fulfill(status=200, body=json.dumps(METADATA), headers={"content-type": "application/json"})
                else:
                    route.fulfill(status=404, body=json.dumps({"detail": "x"}), headers={"content-type": "application/json"})
            else:
                route.fulfill(status=200, body=SVG, headers={"content-type": "image/svg+xml"})
        page.route(f"**{TRACK_PREFIX}**", serve_map)
        self._push(page, {"topic": "trackGeometry", "data": {"url": MAP_URL}})
        page.wait_for_function("document.querySelectorAll('#trackMap svg.track-base-layer').length === 1", timeout=WAIT_MS)
        page.wait_for_timeout(500)
        self.assertEqual(page.evaluate("document.querySelectorAll('.car-marker').length"), 0)
        meta_ready.append(True)
        self._push(page, {"topic": "trackMetadata", "data": {"url": META_URL}})
        page.wait_for_function("document.querySelectorAll('#trackMap .car-marker').length === 1", timeout=WAIT_MS)
        transform = page.evaluate("document.querySelector('#trackMap .car-marker').getAttribute('transform')")
        self.assertRegex(transform, r"^translate\(-?[\d.]+, -?[\d.]+\)$")
        self.assertNotEqual(transform, "translate(0.0, 0.0)")
        self.assertEqual(self.page_errors, [])

    def test_ac9_ac10_map_arrives_then_calibrating_then_ready(self):
        page = self._open("race", map_plan=("building",))
        self._start_generating(page)
        self._wait_all(page, GENERATING)
        self.assertEqual(page.evaluate("document.querySelectorAll('.dm-map svg').length"), 0)
        self.track_requests.clear()
        self._serve_svg_from_now(page)
        self.assertEqual(page.evaluate(
            "(f) => { window.__push(f); return (" + STATUS_JS + ")(" + json.dumps(HOSTS) + "); }", _build("idle")),
            {h: GENERATING for h in HOSTS})
        self._push(page, {"topic": "trackGeometry", "data": {"url": MAP_URL}},
                   {"topic": "trackMetadata", "data": {"url": META_URL}})
        self._wait_all(page, CALIBRATING)
        self.assertGreater(page.evaluate("document.querySelectorAll('#trackMap svg.track-base-layer').length"), 0)
        self.assertGreater(page.evaluate("document.querySelectorAll('.dm-map .mini-pan').length"), 0)
        self.assertIn(META_URL, self.track_requests)
        self._push(page, {"topic": "trackCalibration", "data": {"northHeadingDeg": 12.0}, "offset_ms": 2000})
        self._wait_all(page, None)
        self.assertEqual(self.page_errors, [])

    def _serve_svg_from_now(self, page):
        def serve_map(route):
            path = urlsplit(route.request.url).path
            self.track_requests.append(path)
            if path.endswith("/metadata"):
                route.fulfill(status=200, body=json.dumps(METADATA), headers={"content-type": "application/json"})
            else:
                route.fulfill(status=200, body=SVG, headers={"content-type": "image/svg+xml"})
        page.route(f"**{TRACK_PREFIX}**", serve_map)

    def test_ac10_late_success_after_failed_updates_the_four_places(self):
        page = self._open("race", map_plan=("building",))
        self._push(page, _build("failed"), _full(), _restore([TRACK_CIRCUIT]))
        self._wait_all(page, NONE)
        self._serve_svg_from_now(page)
        self._push(page, _build("idle"), {"topic": "trackGeometry", "data": {"url": MAP_URL}},
                   {"topic": "trackMetadata", "data": {"url": META_URL}})
        self._wait_all(page, CALIBRATING)

    def test_ac10_map_found_by_the_retry_loop_also_loads_the_metadata(self):
        page = self._open("race", map_plan=("building", "svg"), fast_retry=True)
        self._push(page, _full(startTime=START, duration=5.0), _build("building"), _restore([TRACK_CIRCUIT]))
        page.wait_for_function("document.querySelectorAll('#trackMap svg.track-base-layer').length > 0", timeout=WAIT_MS)
        page.wait_for_timeout(300)
        self.assertIn(MAP_URL, self.track_requests)
        self.assertIn(META_URL, self.track_requests)
        self._wait_all(page, CALIBRATING)

    def test_replay_gap_live_rows_without_track_calibration_clear_the_message(self):
        page = self._open("race", map_plan=("svg",))
        self._push(page, _full(startTime=START, duration=900.0, offset=800.0), _build("idle"),
                   _restore([TRACK_CIRCUIT], offset_ms=800000), {"topic": "state:restore-done", "data": {}})
        self._wait_all(page, CALIBRATING)
        self._push(page, {"topic": "trackGeometry", "data": {"url": MAP_URL}})
        page.wait_for_function("document.querySelectorAll('#trackMap svg.track-base-layer').length === 1", timeout=WAIT_MS)
        page.wait_for_timeout(500)
        self._wait_all(page, CALIBRATING)
        self._push(page, {"topic": "batch", "data": [
            {"topic": "livePosition:1", "data": {"x": 1, "y": 2, "dp": 10.0}, "offset_ms": 800500},
            {"topic": "liveTelemetry:1", "data": {"speed": 280}, "offset_ms": 800500}]})
        self._wait_all(page, None)

    def test_ac11_seek_before_the_calibration_offset_shows_calibrating_again(self):
        page = self._open("race", map_plan=("svg",))
        self._push(page, _full(startTime=START, duration=900.0, offset=800.0), _build("idle"),
                   _restore([TRACK_CIRCUIT, {"topic": "trackCalibration", "data": {}, "offset_ms": 600000}],
                            offset_ms=800000),
                   {"topic": "state:restore-done", "data": {}})
        self._wait_all(page, None)
        self._push(page, _restore([TRACK_CIRCUIT], offset_ms=100000), {"topic": "state:restore-done", "data": {}})
        self._wait_all(page, CALIBRATING)
        self._push(page, _restore([TRACK_CIRCUIT, {"topic": "trackCalibration", "data": {}, "offset_ms": 600000}],
                                  offset_ms=700000), {"topic": "state:restore-done", "data": {}})
        self._wait_all(page, None)

    def _status_frame(self, **extra):
        data = {"isPlaying": False, "speed": 1, "finished": False}
        data.update(extra)
        return {"topic": "state:status", "data": data}

    def _calibrating_with_the_map(self, page, **full_extra):
        self._push(page, _full(startTime=START, duration=900.0, offset=800.0, **full_extra), _build("idle"),
                   _restore([TRACK_CIRCUIT, DRIVERS, RC_ROW], offset_ms=800000),
                   {"topic": "state:restore-done", "data": {}})
        self._push(page, {"topic": "trackGeometry", "data": {"url": MAP_URL}})
        page.wait_for_function("document.querySelectorAll('#trackMap svg.track-base-layer').length === 1", timeout=WAIT_MS)
        self._wait_all(page, CALIBRATING)

    def test_fc1_map_loaded_and_the_session_finished_without_calibration_shows_the_refresh_notice(self):
        page = self._open("race", map_plan=("svg",))
        self._calibrating_with_the_map(page)
        self._push(page, self._status_frame(isPlaying=True))
        self._wait_all(page, CALIBRATING)
        page.click(".dash-selbtn")
        page.wait_for_function("getComputedStyle(document.querySelector('.dm-map')).display !== 'none'", timeout=WAIT_MS)
        self._push(page, self._status_frame(finished=True))
        self._wait_all(page, REFRESH)
        for sel in ("#trackMap", ".dm-map", "#dashboardContainer"):
            self._assert_style_of_calibrating(page, sel)
        self._show_trace(page)
        self._assert_style_of_calibrating(page, "#telemetryChartWrapper")
        self.assertEqual(page.evaluate("document.querySelectorAll('[inert]').length"), 0)
        self.assertEqual(self.page_errors, [])

    def test_fc1_live_session_that_ended_without_calibration_shows_the_same_notice(self):
        page = self._open("race", map_plan=("svg",))
        self._calibrating_with_the_map(page, isLive=True)
        self._push(page, self._status_frame(finished=True))
        self._wait_all(page, REFRESH)

    def test_fc1_a_running_session_with_the_map_loaded_keeps_calibrating(self):
        page = self._open("race", map_plan=("svg",))
        self._calibrating_with_the_map(page)
        self._push(page, self._status_frame(isPlaying=True),
                   {"topic": "state:clock", "data": {"offset": 801.0, "duration": 900.0}})
        page.wait_for_timeout(300)
        self._wait_all(page, CALIBRATING)

    def test_fc1_seek_back_after_the_notice_keeps_it_and_a_calibration_row_clears_it(self):
        page = self._open("race", map_plan=("svg",))
        self._calibrating_with_the_map(page)
        self._push(page, self._status_frame(finished=True))
        self._wait_all(page, REFRESH)
        self._push(page, self._status_frame(), _restore([TRACK_CIRCUIT], offset_ms=100000),
                   {"topic": "state:restore-done", "data": {}})
        self._wait_all(page, REFRESH)
        self._push(page, {"topic": "batch", "data": [
            {"topic": "livePosition:1", "data": {"x": 1, "y": 2, "dp": 10.0}, "offset_ms": 100500}]})
        self._wait_all(page, None)

    def test_fc1_seek_back_when_the_calibration_exists_still_shows_calibrating_not_the_notice(self):
        page = self._open("race", map_plan=("svg",))
        self._push(page, _full(startTime=START, duration=900.0, offset=800.0), _build("idle"),
                   _restore([TRACK_CIRCUIT, {"topic": "trackCalibration", "data": {}, "offset_ms": 600000}],
                            offset_ms=800000),
                   {"topic": "state:restore-done", "data": {}}, {"topic": "trackGeometry", "data": {"url": MAP_URL}})
        self._wait_all(page, None)
        self._push(page, self._status_frame(finished=True))
        self._wait_all(page, None)
        self._push(page, self._status_frame(), _restore([TRACK_CIRCUIT], offset_ms=100000),
                   {"topic": "state:restore-done", "data": {}})
        self._wait_all(page, CALIBRATING)

    def test_fc1_a_session_that_finished_without_a_map_still_says_no_map_available(self):
        page = self._open("race", map_plan=("building",))
        self._push(page, _full(startTime=START, duration=900.0, offset=800.0), _build("failed"),
                   _restore([TRACK_CIRCUIT], offset_ms=800000), self._status_frame(finished=True))
        self._wait_all(page, NONE)

    def test_ac26_live_tab_before_the_first_row_gets_a_duration_and_seek_live_lands_on_it(self):
        page = self._open("race", map_plan=("building",))
        self._push(page, _full(isLive=True), _build("building"),
                   {"topic": "state:clock", "data": {"offset": 0, "duration": 42.0}})
        self.assertEqual(page.evaluate("F1Unleashed.messageBus.duration"), 42.0)
        self._push(page, _full(isLive=True, startTime=START, duration=0, offset=0))
        self.assertEqual(page.evaluate("F1Unleashed.messageBus.duration"), 42.0)
        page.evaluate("F1Unleashed.playback.seekLive()")
        self.assertEqual(page.evaluate("window.__wsSent.filter((c) => c.cmd === 'seek')"),
                         [{"cmd": "seek", "offset": 42.0}])


if __name__ == "__main__":
    unittest.main()
