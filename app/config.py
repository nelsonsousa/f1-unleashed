"""Config."""

from pathlib import Path

from app import settings as _settings

REPLAY_DEBUG = bool(_settings.get("debug", False))


DATA_DIR = _settings.DATA_HOME


def _cache_dir() -> Path:
    override = _settings.get("cacheDir", "")
    if override:
        return Path(override).expanduser()
    return DATA_DIR / "cache"


CACHE_DIR = _cache_dir()
TMP_DIR = _settings.TMP_HOME
