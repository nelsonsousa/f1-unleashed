"""Settings hardening support."""
import copy
import json
from pathlib import Path

from app import settings as settings_store

REPO_ROOT = Path(__file__).resolve().parent.parent

URL = "/api/v1/settings"
CACHE_URL = "/api/v1/settings/cache-location"
PICK_URL = "/api/v1/settings/pick-folder"

HOOK_NAME = "".join(["webhook", "Url"])
HOOK_PATH = "ntfy." + HOOK_NAME

HOOK_SCHEMELESS = "/".join(["ntfy.sh", "test-topic-synthetic"])
HOOK_SENTINEL = ".".join(["https://sentinel-hook-y4", "invalid"])
HOOK_EVIL = ".".join(["https://evil-hook-z9", "invalid"])
EVIL_URL = "https://attacker.example"

_BOOLS = (
    "debug", "teamRadioAutoplay",
    "audio.practice", "audio.qualifying", "audio.race",
    "teamRadio.practice", "teamRadio.qualifying", "teamRadio.race",
    "keepFiles.practice", "keepFiles.qualifying", "keepFiles.race",
    "ntfy.sessionLive", "ntfy.preSession", "ntfy.tokenExpiry",
    "ntfy.repeat", "ntfy.newTopicDetected",
    "metrics.clientBeacon",
)
_NUMBERS = (
    "ntfy.preSessionLeadMinutes",
    "auth.expiryWarningHours", "auth.expiryCheckIntervalSeconds",
    "scheduler.scheduleRefreshIntervalSeconds",
    "scheduler.serverReadyGraceSeconds", "scheduler.pollDefaultSeconds",
    "scheduler.pollNearSeconds", "scheduler.pollImminentSeconds",
    "scheduler.pollErrorRecoverySeconds",
)
_STRINGS = (HOOK_PATH,)
_SECRETS = ("ds.key",)
_LISTS = (
    "alerts.favouriteDrivers", "alerts.favouriteTeams",
    "topics.common", "topics.raceOnly",
)

TABLE_A: dict = {
    **dict.fromkeys(_BOOLS, "bool"),
    **dict.fromkeys(_NUMBERS, "number"),
    **dict.fromkeys(_STRINGS, "string"),
    **dict.fromkeys(_LISTS, "string_list"),
    **dict.fromkeys(_SECRETS, "secret"),
}

SERVER_MANAGED = ("cacheDir", "_cacheDir", "_dataDir", "_dataHome", "_port")

SECTION_D = (
    "scheduler.postChequeredGraceMinutes",
    "scheduler.fiaDocumentSyncIntervalSeconds",
    "audio.bufferMinSeconds",
    "audio.bufferMaxSeconds",
    "audio.bufferStartSeconds",
    "audio.segmentSeconds",
    "audio.adaptiveBuffer",
    "endpoints.rdioAudioUrl",
)

SECTION_C = (
    "endpoints.f1LivetimingBase", "endpoints.f1LivetimingStaticPath",
    "endpoints.f1LivetimingSessionInfoPath", "endpoints.f1CalendarIcsUrl",
    "endpoints.rdioAudioUrl",
    "signalr.connectionPath", "signalr.negotiatePath",
    "weather.forecastUrl", "weather.archiveUrl",
)

VALUE_FOR_TAG = {
    "bool": True,
    "number": 12.5,
    "string": "plain-text",
    "string_list": ["NOR", "McLaren"],
    "secret": "plain-text",
}


def nest(dotted: str, value) -> dict:
    out: dict = {}
    cur = out
    parts = dotted.split(".")
    for p in parts[:-1]:
        cur[p] = {}
        cur = cur[p]
    cur[parts[-1]] = value
    return out


def deep_merge(a: dict, b: dict) -> dict:
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            deep_merge(a[k], v)
        else:
            a[k] = copy.deepcopy(v)
    return a


def dialog_body(overrides: dict | None = None) -> dict:
    body: dict = {}
    for key, tag in TABLE_A.items():
        deep_merge(body, nest(key, copy.deepcopy(VALUE_FOR_TAG[tag])))
    for dotted, value in (overrides or {}).items():
        deep_merge(body, nest(dotted, value))
    return body


def leaves(node: dict, prefix: str = ""):
    for k, v in node.items():
        if isinstance(v, dict) and v:
            yield from leaves(v, prefix + k + ".")
        else:
            yield prefix + k, v


def get_path(node, dotted: str):
    cur = node
    for p in dotted.split("."):
        cur = cur[p]
    return cur


def has_path(node, dotted: str) -> bool:
    cur = node
    for p in dotted.split("."):
        if not isinstance(cur, dict) or p not in cur:
            return False
        cur = cur[p]
    return True


def materialised_install(extra: dict | None = None) -> dict:
    data = copy.deepcopy(settings_store.DEFAULTS)
    data["cacheDir"] = "/stored/cache"
    deep_merge(data, nest("scheduler.postChequeredGraceMinutes", 7))
    deep_merge(data, nest("endpoints.rdioAudioUrl", "https://retired.example/audio"))
    for k, v in (extra or {}).items():
        deep_merge(data, nest(k, v))
    return data


class Store:
    """Store."""

    def __init__(self, tmp_path, monkeypatch):
        self.home = tmp_path
        self.file = tmp_path / "settings.json"
        monkeypatch.setattr(settings_store, "DATA_HOME", self.home)
        monkeypatch.setattr(settings_store, "SETTINGS_FILE", self.file)
        monkeypatch.setattr(settings_store, "_cache", None)

    def write(self, obj: dict) -> None:
        self.file.write_text(json.dumps(obj))
        settings_store._cache = None

    def read(self) -> dict:
        return json.loads(self.file.read_text())

    def snapshot(self):
        raw = self.file.read_bytes() if self.file.exists() else None
        return raw, copy.deepcopy(settings_store.load())

    def stored_hook(self):
        return settings_store.load().get("ntfy", {}).get(HOOK_NAME)
