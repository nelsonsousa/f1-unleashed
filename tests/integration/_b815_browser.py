import json
import os
import re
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
WAIT_MS = 20000
YEAR = 2026
CACHE_KEY = "2026-09-06_Monza"
SESSION_QUERY = f"?year={YEAR}&event={CACHE_KEY}&session=Race"
TRACK_PREFIX = f"/api/v1/tracks/{YEAR}/{CACHE_KEY}/"
MAP_URL = TRACK_PREFIX + "map"
META_URL = TRACK_PREFIX + "metadata"
START = "2026-09-06T13:00:00+00:00"

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 800">'
       '<g class="track"><path class="track-outline" d="M100 100 L900 100 L900 700 L100 700 Z"/>'
       '<path d="M100 100 L900 100 L900 700 L100 700 Z"/></g></svg>')
METADATA = {"centreline_points_pdf": [[100, 100], [900, 100], [900, 700], [100, 700]], "svg_to_meters": 1.0}

FAKE_WS = """
window.__wsSent = [];
window.__errors = [];
class FakeWebSocket {
    constructor(url) { this.url = url; this.readyState = 1; window.__ws = this; }
    send(text) { window.__wsSent.push(JSON.parse(text)); }
    close() { this.readyState = 3; }
}
FakeWebSocket.CONNECTING = 0; FakeWebSocket.OPEN = 1; FakeWebSocket.CLOSING = 2; FakeWebSocket.CLOSED = 3;
window.WebSocket = FakeWebSocket;
window.__push = (frame) => window.__ws.onmessage({ data: JSON.stringify(frame) });
"""

LOCATE_JS = """
window.__f1locate = (names, allowWindow = true) => {
    if (allowWindow) for (const n of names) if (typeof window[n] === 'function') return { parent: window, key: n };
    const roots = [];
    if (window.F1Unleashed) roots.push(window.F1Unleashed);
    for (const k of ['F1TrackMap', 'F1Dashboard', 'F1MapStatus']) if (window[k]) roots.push(window[k]);
    const seen = new Set();
    const queue = roots.map((r) => [r, 0]);
    while (queue.length) {
        const [o, d] = queue.shift();
        if (!o || typeof o !== 'object' || seen.has(o)) continue;
        seen.add(o);
        for (const n of names) if (typeof o[n] === 'function') return { parent: o, key: n };
        if (d < 3) for (const k of Object.keys(o)) { if (k === 'messageBus' || k === 'listeners') continue; try { queue.push([o[k], d + 1]); } catch (e) {} }
    }
    return null;
};
window.__f1reach = (names) => {
    if (!window.F1Unleashed) return null;
    const seen = new Set();
    const queue = [[window.F1Unleashed, 0]];
    while (queue.length) {
        const [o, d] = queue.shift();
        if (!o || (typeof o !== 'object' && typeof o !== 'function') || seen.has(o)) continue;
        seen.add(o);
        for (const n of names) if (n in o && o[n] !== undefined) return typeof o[n];
        if (d < 3) for (const k of Object.keys(o)) { try { queue.push([o[k], d + 1]); } catch (e) {} }
    }
    return null;
};
window.__spies = [];
window.__f1spy = (names, replacement, allowWindow = true) => {
    const found = window.__f1locate(names, allowWindow);
    if (!found) return -1;
    const calls = [];
    const orig = found.parent[found.key];
    found.parent[found.key] = function (...args) {
        calls.push(args.map((a) => (typeof a === 'string' || typeof a === 'number' ? a : typeof a)));
        return replacement === undefined ? orig.apply(this, args) : replacement(...args);
    };
    window.__spies.push({ calls, found, orig });
    return window.__spies.length - 1;
};
window.__f1replace = (names, fn, allowWindow = true) => {
    const found = window.__f1locate(names, allowWindow);
    if (!found) return false;
    found.parent[found.key] = fn;
    return true;
};
window.__f1has = (names, allowWindow = true) => !!window.__f1locate(names, allowWindow);
"""

RESOLVE_JS = """(callee) => {
    try { return typeof (new Function('return ' + callee))(); } catch (e) { return 'missing:' + e.name; }
}"""

DISCOVER_JS = """() => {
    const out = [];
    for (const el of document.querySelectorAll('*')) {
        for (const attr of el.getAttributeNames()) {
            if (/^on(click|input|change|submit)$/.test(attr)) out.push([attr, el.getAttribute(attr)]);
        }
    }
    return out;
}"""

CALLEE = re.compile(r"^\s*([A-Za-z_$][\w$.]*)\s*\(")


def chromium_path():
    return os.environ.get("CHROMIUM_PATH") or shutil.which("chromium") or shutil.which("chromium-browser")


def browser_required():
    return os.environ.get("F1_REQUIRE_BROWSER") == "1"


def callee_of(expression):
    m = CALLEE.match(expression)
    return m.group(1) if m else None


def leaf_of(callee):
    return callee.split(".")[-1]


def full_frame(**extra):
    data = {"sessionType": "race", "isLive": False, "duration": 900.0, "offset": 5.0, "year": YEAR,
            "cacheKey": CACHE_KEY, "startTime": START, "endTime": None, "events": [], "isPlaying": False}
    data.update(extra)
    return {"topic": "state:full", "data": data}


EVENT = {
    "round": "1", "name": "Italian Grand Prix", "location": "Monza", "country": "Italy", "date": "2020-09-06",
    "cache_key": "2020-09-06_Monza", "track_map": False, "calibrated": False,
    "sessions": [
        {"name": "Practice 1", "date_utc": "2020-09-04T11:30:00Z"},
        {"name": "Practice 2", "date_utc": "2020-09-04T15:00:00Z"},
        {"name": "Qualifying", "date_utc": "2020-09-05T14:00:00Z"},
        {"name": "Race", "date_utc": "2020-09-06T13:00:00Z"},
    ],
}
CACHED = [
    {"name": "2020_2020-09-04_Monza_Practice1", "path": "/x/p1", "year": "2020", "location": "Monza",
     "session": "Practice1", "size_mb": 12.5, "modified": "2020-09-04T12:00:00", "has_jsonl": True,
     "data_status": "present", "audio_status": "absent", "weather_status": "absent"},
    {"name": "2020_2020-09-05_Monza_Qualifying", "path": "/x/q", "year": "2020", "location": "Monza",
     "session": "Qualifying", "size_mb": 20.0, "modified": "2020-09-05T15:00:00", "has_jsonl": True,
     "data_status": "present", "audio_status": "absent", "weather_status": "absent"},
]


class BrowserCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None or chromium_path() is None:
            if browser_required():
                raise AssertionError("playwright or chromium missing while F1_REQUIRE_BROWSER=1")
            raise unittest.SkipTest("playwright or chromium unavailable")
        cls.api = TestClient(app)
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(
            executable_path=chromium_path(),
            args=["--no-sandbox", "--disable-dev-shm-usage", "--no-proxy-server"])
        cls.addClassCleanup(cls.browser.close)

    def open(self, path, *, settings=None, put_response=None, colors=None, cached=None, mutate_html=None,
             track="building", routes=None, dialogs=True, init=""):
        self.requests = []
        self.errors = []
        self.bad_assets = []
        self.dialogs = []
        self.state = {"settings": settings if settings is not None else {}, "cached": list(CACHED if cached is None else cached),
                      "track": track, "meta": False}
        colors_body = colors if colors is not None else {"byCarNumber": {}, "default": "#888888"}
        extra_routes = routes or {}

        def json_response(route, body, status=200):
            route.fulfill(status=status, body=json.dumps(body), headers={"content-type": "application/json"})

        def api(route, parts, method, body):
            p = parts.path
            for prefix, handler in extra_routes.items():
                if p.startswith(prefix):
                    handler(route, parts, method, body)
                    return
            if p == "/api/v1/team-colors":
                json_response(route, colors_body)
            elif p == "/api/v1/settings" and method == "GET":
                json_response(route, self.state["settings"])
            elif p == "/api/v1/settings" and method == "PUT":
                if put_response is not None:
                    self.state["settings"] = put_response
                else:
                    merged = dict(self.state["settings"])
                    merged.update(body or {})
                    self.state["settings"] = merged
                json_response(route, self.state["settings"])
            elif p == "/api/v1/version":
                json_response(route, {"version": "0.0.0-test"})
            elif p == "/api/v1/auth/status":
                json_response(route, {"is_authenticated": False})
            elif p == "/api/v1/auth/browser-login":
                json_response(route, {"success": False, "error": "stub login refused"})
            elif p == "/api/v1/years":
                json_response(route, {"years": [2020]})
            elif p == "/api/v1/schedule/2020":
                json_response(route, {"events": [EVENT]})
            elif p == "/api/v1/schedule/live-session":
                route.fulfill(status=204, body="")
            elif p == "/api/v1/schedule/next-session":
                json_response(route, {"event_name": "Future GP", "session_name": "Race", "session_date": "2099-01-01T13:00:00Z"})
            elif p == "/api/v1/livetiming/cached" and method == "GET":
                json_response(route, self.state["cached"])
            elif p.startswith("/api/v1/livetiming/cached/") and method == "DELETE":
                json_response(route, {"ok": True})
            elif p == "/api/v1/livetiming/fetch" and method == "POST":
                json_response(route, {"ok": True})
            elif p == "/api/v1/livetiming/open-cache-folder" and method == "POST":
                json_response(route, {"ok": True})
            elif p.startswith("/api/v1/tracks/"):
                self.track(route, p)
            elif p.startswith("/api/v1/livetiming/teamradio/"):
                route.fulfill(status=404, body="")
            else:
                json_response(route, {})

        def serve(route):
            req = route.request
            parts = urlsplit(req.url)
            if f"{parts.scheme}://{parts.netloc}" != ORIGIN:
                route.abort()
                return
            body = None
            if req.post_data:
                try:
                    body = json.loads(req.post_data)
                except ValueError:
                    body = req.post_data
            if parts.path.startswith("/api/"):
                self.requests.append((req.method, parts.path + (f"?{parts.query}" if parts.query else ""), body))
                api(route, parts, req.method, body)
                return
            target = parts.path + (f"?{parts.query}" if parts.query else "")
            resp = self.api.get(target)
            content = resp.content
            if mutate_html and "text/html" in resp.headers.get("content-type", ""):
                content = mutate_html(content.decode("utf-8")).encode("utf-8")
            route.fulfill(status=resp.status_code, body=content,
                          headers={"content-type": resp.headers.get("content-type", "text/html")})

        page = self.browser.new_page(viewport={"width": 1600, "height": 1000})
        self.addCleanup(page.close)
        page.set_default_timeout(WAIT_MS)
        page.set_default_navigation_timeout(WAIT_MS)

        def on_response(resp):
            parts = urlsplit(resp.url)
            if (f"{parts.scheme}://{parts.netloc}" == ORIGIN and resp.status >= 400
                    and not parts.path.startswith("/api/")):
                self.bad_assets.append(f"{resp.status} {parts.path}")

        def on_dialog(dialog):
            self.dialogs.append(dialog.message)
            dialog.accept()

        page.on("response", on_response)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("console", lambda m: self.errors.append(m.text)
                if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
        if dialogs:
            page.on("dialog", on_dialog)
        page.add_init_script(FAKE_WS + LOCATE_JS + init)
        page.route("**/*", serve)
        page.goto(f"{ORIGIN}{path}", wait_until="load")
        return page

    def track(self, route, path):
        if path.endswith("/metadata"):
            if self.state["meta"]:
                route.fulfill(status=200, body=json.dumps(METADATA), headers={"content-type": "application/json"})
            else:
                route.fulfill(status=404, body=json.dumps({"detail": "not built", "buildable": True}),
                              headers={"content-type": "application/json"})
        elif self.state["track"] == "svg":
            route.fulfill(status=200, body=SVG, headers={"content-type": "image/svg+xml"})
        else:
            route.fulfill(status=404, body=json.dumps({"detail": "x", "buildable": self.state["track"] == "building"}),
                          headers={"content-type": "application/json"})

    def session(self, **kwargs):
        page = self.open(f"/race{SESSION_QUERY}", **kwargs)
        page.wait_for_function("window.__ws && typeof window.__ws.onmessage === 'function'", timeout=WAIT_MS)
        return page

    def push(self, page, *frames):
        for frame in frames:
            page.evaluate("(f) => window.__push(f)", frame)

    def sent(self, page):
        return page.evaluate("window.__wsSent")

    def clear_sent(self, page):
        page.evaluate("window.__wsSent = []")

    def resolve(self, page, callee):
        return page.evaluate(RESOLVE_JS, callee)

    def discover(self, page):
        return page.evaluate(DISCOVER_JS)

    def spy(self, page, names, replacement_js=None, allow_window=True):
        if replacement_js is None:
            idx = page.evaluate("([n, a]) => window.__f1spy(n, undefined, a)", [names, allow_window])
        else:
            idx = page.evaluate("([n, r, a]) => window.__f1spy(n, new Function('return ' + r)(), a)", [names, replacement_js, allow_window])
        self.assertGreaterEqual(idx, 0, f"no member named any of {names} is reachable on window or window.F1Unleashed")
        return idx

    def spy_calls(self, page, idx):
        return page.evaluate("(i) => window.__spies[i].calls", idx)

    def assert_clean(self):
        self.assertEqual(self.errors, [])
        self.assertEqual(self.bad_assets, [])
