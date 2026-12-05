import shutil
import unittest
from pathlib import Path

CSS = Path(__file__).resolve().parents[2] / "static" / "css" / "home.css"
CHROMIUM = shutil.which("chromium") or shutil.which("chromium-browser")

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

THUMB = '<div class="gp-thumb gp-thumb-missing"><svg viewBox="0 0 24 24"><rect width="24" height="24"/></svg></div>'


def _page_html(columns):
    cards = "".join(
        f'<div class="gp-card" data-round="{i}"><div class="gp-row1"><span class="gp-round">R{i}</span></div>'
        f'<div class="gp-name">Italian Grand Prix</div><div class="gp-loc">Monza, Italy</div>'
        f'<div class="gp-date">Sep 4 - Sep 6</div>{THUMB}</div>'
        for i in range(columns)
    )
    return (f"<html><head><style>:root{{--bg-card:#111;--border:#333;--text-primary:#fff;--text-secondary:#aaa;"
            f"--accent:#e10600}}body{{margin:0}}{CSS.read_text(encoding='utf-8')}</style></head>"
            f'<body><div class="schedule-grid" id="g">{cards}</div></body></html>')


@unittest.skipIf(sync_playwright is None or CHROMIUM is None, "chromium/playwright unavailable")
class HomeTileLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._pw = sync_playwright().start()
        cls.addClassCleanup(cls._pw.stop)
        try:
            cls._browser = cls._pw.chromium.launch(executable_path=CHROMIUM, args=["--no-sandbox"])
        except Exception as error:
            raise unittest.SkipTest(f"chromium failed to launch: {str(error).splitlines()[0]}")
        cls.addClassCleanup(cls._browser.close)

    def _open(self, width):
        page = self._browser.new_page(viewport={"width": width, "height": 900})
        self.addCleanup(page.close)
        page.set_content(_page_html(6))
        self.assertEqual(page.evaluate("window.innerWidth"), width)
        return page

    def test_text_boxes_stop_before_the_thumbnail_at_desktop_width(self):
        page = self._open(1280)
        rects = page.evaluate("""() => {
            const card = document.querySelector('.gp-card');
            const r = (s) => card.querySelector(s).getBoundingClientRect();
            return {thumb: r('.gp-thumb').left, name: r('.gp-name').right,
                    loc: r('.gp-loc').right, date: r('.gp-date').right};
        }""")
        for key in ("name", "loc", "date"):
            self.assertLessEqual(rects[key], rects["thumb"], key)

    def test_thumbnail_is_displayed_at_desktop_width(self):
        page = self._open(1280)
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.gp-thumb')).display"), "flex")

    def test_thumbnail_is_hidden_on_phone_width_and_text_uses_full_width(self):
        page = self._open(390)
        self.assertEqual(page.evaluate("getComputedStyle(document.querySelector('.gp-thumb')).display"), "none")
        widths = page.evaluate("""() => {
            const card = document.querySelector('.gp-card');
            const w = (s) => card.querySelector(s).getBoundingClientRect().width;
            const inner = card.clientWidth - 32;
            return {inner, loc: w('.gp-loc'), date: w('.gp-date'), name: w('.gp-name')};
        }""")
        for key in ("loc", "date", "name"):
            self.assertAlmostEqual(widths[key], widths["inner"], delta=1, msg=key)


if __name__ == "__main__":
    unittest.main()
