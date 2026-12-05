"""Settings."""

import hashlib
import json
import logging
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

_INSTANCE_FILE = Path(__file__).resolve().parent.parent / "instance.env"


def _parse_instance_file(text: str, key: str) -> Optional[str]:
    """Parse instance file."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        if k.strip() == key:
            return v.strip().strip('"').strip("'") or None
    return None


def _instance_override(key: str) -> Optional[str]:
    """Instance override."""
    env = os.environ.get(key)
    if env:
        return env
    try:
        return _parse_instance_file(_INSTANCE_FILE.read_text(), key)
    except OSError:
        return None


def instance_port(default: int = 1950) -> int:
    """Instance port."""
    val = _instance_override("PORT")
    try:
        return int(val) if val else default
    except ValueError:
        return default


ALLOWED_HOSTS_ENV = "F1UNLEASHED_ALLOWED_HOSTS"
DEFAULT_ALLOWED_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1"})

_HOST_NAME_RE = re.compile(r"^[a-z0-9_-]+(\.[a-z0-9_-]+)*$")
_HOST_IPV6_RE = re.compile(r"^\[[0-9a-f:.]+\]$")
_PORT_RE = re.compile(r"^[0-9]{1,5}$")


def normalise_host(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip().lower()
    if not value:
        return None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        host, rest = value[:end + 1], value[end + 1:]
        if rest and not (rest.startswith(":") and _PORT_RE.match(rest[1:])):
            return None
        return host if _HOST_IPV6_RE.match(host) else None
    count = value.count(":")
    if count > 1:
        return None
    host = value
    if count == 1:
        host, _, port = value.partition(":")
        if not _PORT_RE.match(port):
            return None
    return host if _HOST_NAME_RE.match(host) else None


def parse_allowed_hosts(raw: Optional[str]) -> frozenset[str]:
    hosts = set(DEFAULT_ALLOWED_HOSTS)
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        host = normalise_host(entry)
        if host is None:
            logger.warning("ignoring invalid %s entry: %r", ALLOWED_HOSTS_ENV, entry)
        else:
            hosts.add(host)
    return frozenset(hosts)


def load_allowed_hosts() -> frozenset[str]:
    return parse_allowed_hosts(_instance_override(ALLOWED_HOSTS_ENV))


ALLOWED_HOSTS: frozenset[str] = load_allowed_hosts()


def host_allowed(value: Optional[str]) -> bool:
    host = normalise_host(value)
    return host is not None and host in ALLOWED_HOSTS


def origin_allowed(origin: Optional[str]) -> bool:
    if origin is None:
        return False
    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    if parts.path or parts.query or parts.fragment or "@" in parts.netloc:
        return False
    return host_allowed(parts.netloc)


def _os_data_home() -> Path:
    override = _instance_override("F1UNLEASHED_DATA_HOME")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") \
            or str(Path.home() / "AppData" / "Local")
        return Path(base) / "F1Unleashed"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "F1Unleashed"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "f1unleashed"


def _log_home() -> Path:
    override = _instance_override("F1UNLEASHED_LOG_HOME")
    if override:
        return Path(override).expanduser()
    return DATA_HOME / "log"


_TMP_SHM_DIR = Path("/dev/shm")
_TMP_SHM_MIN_FREE = 1 << 30


def _shm_usable() -> bool:
    try:
        return (_TMP_SHM_DIR.is_dir()
                and os.access(_TMP_SHM_DIR, os.W_OK | os.X_OK)
                and shutil.disk_usage(_TMP_SHM_DIR).free >= _TMP_SHM_MIN_FREE)
    except OSError:
        return False


def _tmp_base() -> Path:
    if any(os.environ.get(k) for k in ("TMPDIR", "TEMP", "TMP")):
        return Path(tempfile.gettempdir())
    if _shm_usable():
        return _TMP_SHM_DIR
    return Path(tempfile.gettempdir())


def _tmp_home() -> Path:
    tag = hashlib.sha1(str(DATA_HOME.resolve()).encode("utf-8")).hexdigest()[:8]
    return _tmp_base() / f"f1unleashed-{tag}"


DATA_HOME = _os_data_home()
SETTINGS_FILE = DATA_HOME / "settings.json"
LOG_HOME = _log_home()
TMP_HOME = _tmp_home()
os.environ.setdefault("SQLITE_TMPDIR", str(TMP_HOME))

_DEFAULTS_FILE = Path(__file__).resolve().parent / "defaults.json"


def _load_defaults() -> dict:
    try:
        with open(_DEFAULTS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise RuntimeError(
            f"Could not load default settings from {_DEFAULTS_FILE}: {e}. "
            "This file ships with the app and must be present and valid JSON; "
            "the app cannot start without it."
        ) from e


DEFAULTS: dict[str, Any] = _load_defaults()

_cache: Optional[dict] = None


def _deep_merge(base: dict, override: Any) -> dict:
    out = dict(base)
    if isinstance(override, dict):
        for k, v in override.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k] = _deep_merge(out[k], v)
            else:
                out[k] = v
    return out


def load() -> dict:
    """Load."""
    global _cache
    if _cache is not None:
        return _cache
    data: Any = {}
    try:
        if SETTINGS_FILE.exists():
            data = json.loads(SETTINGS_FILE.read_text())
    except (json.JSONDecodeError, OSError) as e:
        logger.warning(f"settings load failed ({e}); using defaults")
    _cache = _deep_merge(DEFAULTS, data)
    return _cache


def valid_access_key(key: str) -> bool:
    return key.isascii() and key.isprintable() and " " not in key


def fed_by_ds() -> bool:
    return bool(get("ds.url", ""))


def get(path: str, default: Any = None) -> Any:
    """Get."""
    cur: Any = load()
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def save(updates: dict) -> dict:
    global _cache
    merged = _deep_merge(load(), updates or {})
    DATA_HOME.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(merged, indent=2))
    _cache = merged
    return merged
