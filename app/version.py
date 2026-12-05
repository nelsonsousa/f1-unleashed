"""Version."""

import time
from pathlib import Path

import requests

GITHUB_REPO = "nelsonsousa/f1-unleashed"
_VERSION_FILE = Path(__file__).resolve().parent.parent / "VERSION"
_CACHE_TTL_S = 3600
_cache: dict = {"checked_at": 0.0, "data": None}


def get_version() -> str:
    """Get version."""
    try:
        return _VERSION_FILE.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def _parse(v: str) -> tuple:
    """Parse."""
    out = []
    for part in v.strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def check_latest_release(force: bool = False) -> dict:
    """Check latest release."""
    now = time.time()
    if not force and _cache["data"] is not None \
            and now - _cache["checked_at"] < _CACHE_TTL_S:
        return _cache["data"]

    current = get_version()
    result = {
        "version": current,
        "latest": None,
        "update_available": False,
        "release_url": None,
    }
    try:
        resp = requests.get(
            f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
            timeout=4,
            headers={"Accept": "application/vnd.github+json"},
        )
        if resp.status_code == 200:
            release = resp.json()
            name = (release.get("tag_name") or "").strip() if isinstance(release, dict) else ""
            if name:
                result["latest"] = name
                result["release_url"] = f"https://github.com/{GITHUB_REPO}/releases/tag/{name}"
                result["update_available"] = _parse(name) > _parse(current)
    except requests.RequestException:
        pass

    _cache["data"] = result
    _cache["checked_at"] = now
    return result
