import json
import re
import shutil
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "EyC11oXd"
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

WIDTHS = (1280, 1100, 900, 700, 601, 600, 390)

MEASURE = """() => {
  const rectOf = (el) => { const r = el.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom}; };
  const hit = (a, b) => Math.min(a.r, b.r) - Math.max(a.l, b.l) > 0.5 && Math.min(a.b, b.b) - Math.max(a.t, b.t) > 0.5;
  const out = [];
  for (const card of document.querySelectorAll('.gp-card')) {
    const thumb = card.querySelector('.gp-thumb');
    const shown = getComputedStyle(thumb).display !== 'none';
    const cr = card.getBoundingClientRect();
    const tr = shown ? rectOf(thumb) : null;
    const inner = card.querySelector('.gp-thumb-map svg');
    const glyph = shown && inner ? rectOf(inner) : null;
    const res = {round: card.dataset.round, shown, cardWidth: cr.width, cardHeight: cr.height,
                 thumbW: tr ? tr.r - tr.l : 0, thumbH: tr ? tr.b - tr.t : 0,
                 thumbRight: tr ? cr.right - tr.r : 0, thumbBottom: tr ? cr.bottom - tr.b : 0,
                 contentWidth: card.clientWidth - 32, lines: {}, hitThumb: [], hitGlyph: [], beyondCard: []};
    for (const sel of ['.gp-name', '.gp-loc', '.gp-date']) {
      const el = card.querySelector(sel);
      const range = document.createRange(); range.selectNodeContents(el);
      for (const q of range.getClientRects()) {
        if (q.width <= 0 || q.height <= 0) continue;
        const line = {l: q.left, t: q.top, r: q.right, b: q.bottom};
        if (tr && hit(line, tr)) res.hitThumb.push(sel);
        if (glyph && hit(line, glyph)) res.hitGlyph.push(sel);
        if (q.right > cr.right + 0.5) res.beyondCard.push(sel);
      }
      res.lines[sel] = el.getBoundingClientRect().width;
    }
    out.push(res);
  }
  return out;
}"""


def _shell():
    env = Environment(loader=FileSystemLoader(ROOT / "templates"))
    env.globals["asset"] = lambda path: f"/static/{path}"
    return env.get_template("index.html").render()


@unittest.skipIf(sync_playwright is None or CHROMIUM is None, "chromium/playwright unavailable")
class RealScheduleTileLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schedule = (FIXTURES / "schedule_2026.json").read_text(encoding="utf-8")
        cls.svg = (FIXTURES / "track_map_outline.svg").read_text(encoding="utf-8")
        cls.events = json.loads(cls.schedule)["events"]
        cls._measured = {}
        cls._pw = sync_playwright().start()
        cls.addClassCleanup(cls._pw.stop)
        try:
            cls._browser = cls._pw.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        except Exception as error:
            raise unittest.SkipTest(f"chromium failed to launch: {str(error).splitlines()[0]}")
        cls.addClassCleanup(cls._browser.close)

    def _route(self, route):
        url = route.request.url
        path = url.split("://", 1)[1].split("/", 1)[1].split("?", 1)[0]
        if path == "":
            return route.fulfill(status=200, content_type="text/html", body=_shell())
        if path.startswith("static/"):
            f = ROOT / path
            if f.is_file():
                ctype = "text/css" if f.suffix == ".css" else "application/javascript" if f.suffix == ".js" else "application/octet-stream"
                return route.fulfill(status=200, content_type=ctype, body=f.read_bytes())
            return route.fulfill(status=404, body="")
        if path == "api/v1/years":
            return route.fulfill(status=200, content_type="application/json", body='{"years": [2026]}')
        if path == "api/v1/schedule/2026":
            return route.fulfill(status=200, content_type="application/json", body=self.schedule)
        if path == "api/v1/livetiming/cached":
            return route.fulfill(status=200, content_type="application/json", body="[]")
        if re.fullmatch(r"api/v1/tracks/2026/[^/]+/map", path):
            return route.fulfill(status=200, content_type="image/svg+xml", body=self.svg)
        return route.fulfill(status=404, content_type="application/json", body="{}")

    def _measure(self, width):
        if width not in self._measured:
            self._measured[width] = self._measure_fresh(width)
        return self._measured[width]

    def _measure_fresh(self, width):
        page = self._browser.new_page(viewport={"width": width, "height": 900})
        self.addCleanup(page.close)
        page.route("http://app.test/**", self._route)
        page.goto("http://app.test/", wait_until="load")
        page.wait_for_selector(".gp-card .gp-thumb-map svg", state="attached", timeout=15000)
        page.wait_for_timeout(400)
        self.assertEqual(page.evaluate("window.innerWidth"), width)
        data = page.evaluate(MEASURE)
        self.assertEqual(len(data), 23)
        return data

    def test_fixture_is_the_real_season(self):
        names = [e["name"] for e in self.events]
        self.assertEqual(len(names), 23)
        self.assertIn("Belgian Grand Prix", names)
        self.assertIn("Spa-Francorchamps", [e["location"] for e in self.events])
        self.assertEqual(sum(1 for e in self.events if e["track_map"]), 2)

    def test_no_text_touches_the_thumbnail_at_any_true_viewport(self):
        failures = {}
        for width in WIDTHS:
            data = self._measure(width)
            bad = [f'r{c["round"]}:{",".join(sorted(set(c["hitThumb"] + c["hitGlyph"])))}' for c in data if c["shown"] and (c["hitThumb"] or c["hitGlyph"])]
            if bad:
                failures[width] = f"{len(bad)} of 23 tiles: " + " ".join(bad)
        self.assertEqual(failures, {})

    def test_hidden_thumbnail_leaves_text_the_full_card_width(self):
        for width in WIDTHS:
            for c in self._measure(width):
                if c["shown"]:
                    continue
                for sel, w in c["lines"].items():
                    self.assertAlmostEqual(w, c["contentWidth"], delta=1, msg=f"{width} r{c['round']} {sel}")

    def test_text_stays_inside_the_card(self):
        failures = {}
        for width in WIDTHS:
            bad = [f'r{c["round"]}' for c in self._measure(width) if c["beyondCard"]]
            if bad:
                failures[width] = f"{len(bad)} of 23 tiles: " + " ".join(bad)
        self.assertEqual(failures, {})

    def test_thumbnail_is_shown_on_desktop_and_hidden_on_phone(self):
        self.assertTrue(all(c["shown"] for c in self._measure(1280)))
        self.assertFalse(any(c["shown"] for c in self._measure(390)))
        self.assertFalse(any(c["shown"] for c in self._measure(600)))

    def test_shown_thumbnail_keeps_its_size_and_corner(self):
        for width in WIDTHS:
            for c in self._measure(width):
                if not c["shown"]:
                    continue
                self.assertAlmostEqual(c["thumbW"], 0.4 * (c["cardWidth"] - 2), delta=1.5, msg=f"{width} width")
                self.assertAlmostEqual(c["thumbH"], 0.5 * (c["cardHeight"] - 2), delta=1.5, msg=f"{width} height")
                self.assertAlmostEqual(c["thumbRight"], 11, delta=1.5, msg=f"{width} right")
                self.assertAlmostEqual(c["thumbBottom"], 11, delta=1.5, msg=f"{width} bottom")


if __name__ == "__main__":
    unittest.main()
