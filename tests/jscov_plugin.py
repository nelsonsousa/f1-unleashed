import asyncio
import itertools
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

OUT = os.environ.get("F1_JS_COV_DIR")
ROOT = Path(os.environ.get("F1_JS_ROOT") or Path(__file__).resolve().parent.parent).resolve()
STATIC_PREFIX = "/static/js/"
_counter = itertools.count()
CLOSE_TIMEOUT = float(os.environ.get("F1_JS_COV_TIMEOUT", "5"))


def real_file_url(script_url):
    path = urlparse(script_url).path
    if not path.startswith(STATIC_PREFIX):
        return None
    candidate = ROOT / path.lstrip("/")
    return candidate.as_uri() if candidate.is_file() else None


def keep_static_scripts(result):
    kept = []
    for script in result:
        url = real_file_url(script["url"])
        if url is not None:
            kept.append({**script, "url": url})
    return kept


def write_dump(kept):
    name = f"coverage-pw-{os.getpid()}-{next(_counter)}.json"
    Path(OUT, name).write_text(json.dumps({"result": kept}))


def take_coverage(cdp):
    call = cdp._impl_obj.send("Profiler.takePreciseCoverage")
    return cdp._sync(asyncio.wait_for(call, CLOSE_TIMEOUT))["result"]


def dump_page_coverage(cdp):
    try:
        write_dump(keep_static_scripts(take_coverage(cdp)))
    except Exception as error:
        print(f"jscov_plugin: coverage dump skipped: {type(error).__name__}", file=sys.stderr)


def install():
    from playwright.sync_api import Page

    original_goto, original_close = Page.goto, Page.close

    def start(page):
        if getattr(page, "_jscov", None) is None:
            cdp = page.context.new_cdp_session(page)
            cdp.send("Profiler.enable")
            cdp.send("Profiler.startPreciseCoverage", {"callCount": True, "detailed": True})
            page._jscov = cdp

    def goto(self, *args, **kwargs):
        start(self)
        return original_goto(self, *args, **kwargs)

    def close(self, *args, **kwargs):
        cdp = getattr(self, "_jscov", None)
        if cdp is not None and not self.is_closed():
            dump_page_coverage(cdp)
            self._jscov = None
        return original_close(self, *args, **kwargs)

    Page.goto, Page.close = goto, close


if OUT:
    Path(OUT).mkdir(parents=True, exist_ok=True)
    install()
