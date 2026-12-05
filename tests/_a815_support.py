import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "815A"

PAGES = {
    "home": "/",
    "race": "/race",
    "qualifying": "/qualifying",
    "practice": "/practice",
    "help": "/help",
}
SESSION_PAGES = ("race", "qualifying", "practice")

SF_IDS = [
    "sfModeDot", "sfMode", "sfStreamLight", "sfRate", "sfMsgs", "sfCache",
    "sfAudioLight", "sfAudio", "sfDataBufLabel", "sfDataBuf", "sfAudioBuf",
    "sfDlDataVal", "sfDlAudioVal",
]
POS_WARNING_IDS = ["trackPosWarning", "trackPosWarningMsg", "telePosWarning", "telePosWarningMsg"]

TILE_PARTIALS = {
    "standings": "components/tiles/standings.html",
    "track_map": "components/tiles/track_map.html",
    "telemetry": "components/tiles/telemetry.html",
    "race_control": "components/tiles/race_control.html",
}

_app = None


def app_client():
    global _app
    if _app is None:
        from fastapi.testclient import TestClient
        from app.main import app
        _app = TestClient(app)
    return _app


def render_page(path):
    response = app_client().get(path)
    assert response.status_code == 200, (path, response.status_code)
    return response.text


def normalise(html):
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    html = re.sub(r"\?v=\d+", "", html)
    html = re.sub(r'data-level="[a-z]*"', 'data-level=""', html)
    html = re.sub(r"\s+", " ", html)
    html = re.sub(r">\s+<", "><", html)
    return html.strip()


def render_partial(rel, **kwargs):
    from app.main import templates
    return templates.env.get_template(rel).render(**kwargs)


def root_tile_class(html):
    match = re.search(r'<div class="(tile[^"]*)"', html)
    assert match, html[:200]
    return match.group(1)


def count_id(html, ident):
    return len(re.findall(r'\bid="%s"' % re.escape(ident), html))


def script_srcs(html):
    html = re.sub(r"<!--.*?-->", "", html, flags=re.S)
    return [re.sub(r"\?v=\d+$", "", src) for src in re.findall(r'<script src="([^"]+)"', html)]


def read_template(rel):
    return (ROOT / "templates" / rel).read_text(encoding="utf-8")
