"""Analysis store."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Optional

from app.config import CACHE_DIR, DATA_DIR
from app.services.event_key_service import cache_key_sort_key

logger = logging.getLogger(__name__)

ANALYSIS_DIR = DATA_DIR / "analysis"


def _rel_parts(livetiming_session_path: Path) -> tuple:
    """Rel parts."""
    p = Path(livetiming_session_path)
    try:
        return p.relative_to(CACHE_DIR).parts
    except ValueError:
        pass
    parts = p.parts
    if "cache" in parts:
        return parts[parts.index("cache") + 1:]
    raise ValueError(f"Path {p} is not under the cache root {CACHE_DIR}")


def session_dir(livetiming_session_path: Path) -> Path:
    """Session dir."""
    return ANALYSIS_DIR.joinpath(*_rel_parts(livetiming_session_path))


def save(livetiming_session_path: Path, analysis_type: str, data: Any) -> Path:
    """Save."""
    out_dir = session_dir(livetiming_session_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{analysis_type}.json"
    with open(out_file, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return out_file


def load(livetiming_session_path: Path, analysis_type: str) -> Optional[Any]:
    """Load."""
    out_file = session_dir(livetiming_session_path) / f"{analysis_type}.json"
    if not out_file.exists():
        return None
    try:
        with open(out_file) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        logger.exception("Failed to load %s", out_file)
        return None


def season_dir(year: int) -> Path:
    """Season dir."""
    return ANALYSIS_DIR / str(year)


def save_season(year: int, analysis_type: str, data: Any) -> Path:
    """Save season."""
    out_dir = season_dir(year)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{analysis_type}.json"
    with open(out_file, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    return out_file


def load_season(year: int, analysis_type: str) -> Optional[Any]:
    """Load season."""
    out_file = season_dir(year) / f"{analysis_type}.json"
    if not out_file.exists():
        return None
    try:
        with open(out_file) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        logger.exception("Failed to load %s", out_file)
        return None


def previous_event_dir(livetiming_session_path: Path) -> Optional[Path]:
    """Previous event dir."""
    try:
        rel = _rel_parts(livetiming_session_path)
    except ValueError:
        return None
    if len(rel) < 2:
        return None
    year, cur_event = rel[0], rel[1]
    analysis_year = ANALYSIS_DIR / year
    if not analysis_year.is_dir():
        return None
    cur_sort = cache_key_sort_key(cur_event)
    prev = [
        p for p in sorted(analysis_year.iterdir(), key=lambda p: cache_key_sort_key(p.name))
        if p.is_dir() and cache_key_sort_key(p.name) < cur_sort
    ]
    return prev[-1] if prev else None
