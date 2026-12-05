import shutil
from playwright.sync_api import sync_playwright

def test_close_after_crash_returns():
    chromium = shutil.which("chromium") or shutil.which("chromium-browser")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium, args=["--no-sandbox"])
        page = browser.new_page()
        page.goto("data:text/html,<p>ok</p>")
        try:
            page.goto("chrome://crash", timeout=5000)
        except Exception:
            pass
        page.close()
        browser.close()
