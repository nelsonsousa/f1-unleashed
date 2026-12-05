"""Circuit geo."""

import json
import math
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

_TRACKS_FILE = Path(__file__).parent.parent.parent / "docs" / "reference" / "fia_grade1_tracks.json"


def _normalize(s: str) -> str:
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return s.lower().replace("-", " ").strip()


@lru_cache(maxsize=1)
def _load_tracks() -> list:
    try:
        data = json.loads(_TRACKS_FILE.read_text())
    except (OSError, ValueError):
        return []
    return data.get("tracks", [])


def _find_track(location: str) -> Optional[dict]:
    """Find track."""
    if not location:
        return None
    target = _normalize(location)

    for track in _load_tracks():
        sf = track.get("sf_line")
        loc = track.get("location")
        if not sf or not loc:
            continue
        parts = [_normalize(p) for p in loc.split(",")]
        if target in parts:
            return track
    return None


def location_aliases(location: str) -> list:
    track = _find_track(location)
    if not track:
        return []
    return [part.strip() for part in track["location"].split(",") if part.strip()]


def resolve_sf_anchor(location: str) -> Optional[dict]:
    """Resolve sf anchor."""
    track = _find_track(location)
    return track.get("sf_line") if track else None


def locations_match(a: str, b: str) -> bool:
    """Locations match."""
    string_equal = _normalize(a or "") == _normalize(b or "")
    if string_equal:
        return True

    track_a = _find_track(a)
    track_b = _find_track(b)
    if track_a is None or track_b is None:
        return string_equal

    return track_a.get("circuit_long_name") == track_b.get("circuit_long_name")


def valid_sf_geo(value) -> dict | None:
    """Valid sf geo."""
    if not isinstance(value, dict):
        return None
    for key, limit in (("lat", 90.0), ("lon", 180.0)):
        part = value.get(key)
        if isinstance(part, bool) or not isinstance(part, (int, float)) or not -limit <= part <= limit:
            return None
    return {"lat": value["lat"], "lon": value["lon"]}


def utm_grid_convergence_deg(lat_deg: float, lon_deg: float) -> float:
    """Utm grid convergence deg."""
    lon0 = math.floor((lon_deg + 180.0) / 6.0) * 6.0 - 180.0 + 3.0
    lat = math.radians(lat_deg)
    dlon = math.radians(lon_deg - lon0)
    return math.degrees(math.atan(math.tan(dlon) * math.sin(lat)))
