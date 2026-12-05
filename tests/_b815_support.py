import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "815B"
STATIC_JS = ROOT / "static" / "js"
TEMPLATES = ROOT / "templates"
DEVTOOLS = ROOT.parent / "tools" / "devTools"

LIBRARY_EXPORTS = ("PositionSwap", "CornerLabelLayout", "AacFmp4")
WINDOW_ALLOWLIST = {
    "F1Unleashed": "the single application global",
    "PositionSwap": "D3: in-repo UMD library export",
    "CornerLabelLayout": "D3: in-repo UMD library export",
    "AacFmp4": "D3: in-repo UMD library export",
}

OLD_NAMES = [
    "SESSION_CONFIG", "messageBus", "TEAM_COLORS", "DEFAULT_CAR_COLOR", "loadTeamColors",
    "togglePlayPause", "seekToOffset", "seekLive", "escapeHtml", "F1_SETTINGS", "openSettings",
    "f1IsFavouriteDriver", "f1IsFavouriteTeam", "openPlayerHelp", "F1MapStatus", "F1TrackMap",
    "F1Dashboard", "SEGMENT_LAYOUT", "telemetryToggleLap", "syncSeek", "F1SetSpeed",
    "applyAudioDelay", "adjustAudioOffset", "f1placeAudio", "f1audioSyncDrift",
    "f1audioAvailableNow", "resetAudioToSync", "toggleMute", "handleVolumeChange",
    "playTeamRadio", "stopTeamRadio", "openCacheFolder", "toggleEvent", "closeSessionPopover",
    "downloadSession", "redownloadSession", "downloadAllSessions", "refreshCache",
    "deleteCachedSession", "deleteCachedEvent", "handleLogin", "closeLoginModal",
]

NON_IIFE_SCRIPTS = {
    "base": "static/js/base.js",
    "home": "static/js/home.js",
    "settings": "static/js/settings.js",
    "map_status": "static/js/components/map_status.js",
}

EXEMPT_HANDLER_PREFIXES = ("if (window.history",)

REGEX_PRECEDERS = set("(,=:[!&|?{};")


def app_js_files(include_libs=False):
    out = []
    for path in sorted(STATIC_JS.rglob("*.js")):
        if "lib" in path.relative_to(STATIC_JS).parts and not include_libs:
            continue
        out.append(path)
    return out


def template_files():
    return sorted(TEMPLATES.rglob("*.html"))


def code_only(src):
    out = list(src)
    n = len(src)
    i = 0
    stack = []
    prev = ""

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = src[i]
        mode = stack[-1] if stack else "code"
        if mode == "template":
            if c == "\\":
                blank(i, min(i + 2, n))
                i += 2
                continue
            if c == "`":
                stack.pop()
                prev = "`"
                i += 1
                continue
            if c == "$" and src[i + 1:i + 2] == "{":
                stack.append("expr")
                i += 2
                prev = "{"
                continue
            blank(i, i + 1)
            i += 1
            continue
        if c == "/" and src[i + 1:i + 2] == "/":
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
            continue
        if c == "/" and src[i + 1:i + 2] == "*":
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
            continue
        if c in "'\"":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            blank(i + 1, min(j, n))
            i = j + 1
            prev = c
            continue
        if c == "`":
            stack.append("template")
            i += 1
            continue
        if c == "{" and mode in ("code", "expr"):
            stack.append("brace")
            i += 1
            prev = c
            continue
        if c == "}" and stack:
            top = stack.pop()
            if top == "expr":
                i += 1
                prev = "}"
                continue
            i += 1
            prev = c
            continue
        if c == "/":
            tail = src[max(0, i - 12):i].rstrip()
            if prev == "" or prev in REGEX_PRECEDERS or tail.endswith(("return", "typeof")):
                j = i + 1
                in_class = False
                while j < n and src[j] != "\n":
                    if src[j] == "\\":
                        j += 2
                        continue
                    if src[j] == "[":
                        in_class = True
                    elif src[j] == "]":
                        in_class = False
                    elif src[j] == "/" and not in_class:
                        break
                    j += 1
                blank(i + 1, min(j, n))
                i = j + 1
                prev = "/"
                continue
        if not c.isspace():
            prev = c
        i += 1
    return "".join(out)


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def column0_names(src):
    names = []
    for m in re.finditer(r"^(?:async\s+)?function\s+(\w+)|^(?:const|let|var)\s+(\w+)", src, re.M):
        names.append(m.group(1) or m.group(2))
    return names


def declares(code, name):
    if re.search(r"\b(?:function|const|let|var|class)\s+%s\b" % re.escape(name), code):
        return True
    return re.search(r"\b(?:const|let|var)\s*\{[^}]*\b%s\b[^}]*\}\s*=" % re.escape(name), code) is not None


def rel(path):
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def report(violations, limit=60):
    shown = violations[:limit]
    more = "" if len(violations) <= limit else f" ... and {len(violations) - limit} more"
    return f"{len(violations)} violation(s):\n" + "\n".join(shown) + more


def load_json(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
