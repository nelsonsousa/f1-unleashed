"""Track data processor."""

import asyncio
import hashlib
import json
import logging
import os
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from app import config, parse_alerts, settings
from app.processing.processors.base import Processor
from app.trackmap_core.fetch import DownloadError, fetch_document

logger = logging.getLogger(__name__)

TOPICS = ("trackSource", "trackSectors", "trackCorners")
KEPT_KEYS = ("calibration", "band_m")
RETRY_DELAYS_S = (30, 120, 600)
CALIBRATION_RANGES = {"rotation_deg": (-360.0, 360.0), "scale": (0.5, 2.0),
                      "tx": (-100_000.0, 100_000.0), "ty": (-100_000.0, 100_000.0)}
_meta_lock = threading.Lock()


def _read_meta(event_dir: Path) -> dict:
    try:
        value = json.loads((event_dir / "trackMetadata.json").read_text())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_atomic(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _calibration(data) -> dict | None:
    if not isinstance(data, dict):
        return None
    for key, (low, high) in CALIBRATION_RANGES.items():
        value = data.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            return None
    return {key: data[key] for key in CALIBRATION_RANGES}


def store_calibration(event_dir: Path, calibration: dict) -> None:
    with _meta_lock:
        meta = _read_meta(event_dir)
        if meta.get("calibration") == calibration:
            return
        meta["calibration"] = calibration
        event_dir.mkdir(parents=True, exist_ok=True)
        _write_atomic(event_dir / "trackMetadata.json", json.dumps(meta))


def build_files(event_dir: Path, source: dict, sectors: dict, corners: dict, digest: str) -> None:
    from app.trackmap_core.build import build_from_track_data, validate_track_data
    stage = "validate_track_data"
    try:
        validate_track_data(source, sectors, corners)
        stage = "download"
        pdf = fetch_document(source["url"], source["sha256"], config.TMP_DIR)
        stage = "build"
        svg, meta = build_from_track_data(str(pdf), source, sectors, corners)
    except Exception as exc:
        exc.pdf_stage = stage
        raise
    meta["track_data_digest"] = digest
    event_dir.mkdir(parents=True, exist_ok=True)
    with _meta_lock:
        previous = _read_meta(event_dir)
        meta.update({key: previous[key] for key in KEPT_KEYS if key in previous})
        _write_atomic(event_dir / "trackMap.svg", svg)
        _write_atomic(event_dir / "trackMetadata.json", json.dumps(meta))


class TrackDataProcessor(Processor):
    def __init__(self, bus, session_type: str, session_path: Path):
        super().__init__(bus, session_type)
        self._session_path = Path(session_path)
        self._event_dir = self._session_path.parent
        self._live = False
        self._received: dict = {}
        self._attempted: str | None = None
        self._task: asyncio.Task | None = None
        self._calibrated = False

    def subscribe(self) -> None:
        if not settings.fed_by_ds():
            return
        from app.services.live_capture import live_capture
        self._live = live_capture.is_capturing_path(self._session_path)
        for topic in TOPICS:
            self._bus.on(topic, lambda data, clock_time, topic=topic: self._on_topic(topic, data))
        self._bus.on("trackCalibration", self._on_calibration)
        self._bus.on_clock(self._announce_calibration, priority=-1)

    def _on_calibration(self, data, clock_time: datetime) -> None:
        calibration = _calibration(data)
        if calibration is None:
            return
        self._calibrated = True
        try:
            store_calibration(self._event_dir, calibration)
        except OSError:
            logger.warning("TrackDataProcessor: could not store the calibration in %s", self._event_dir,
                           exc_info=True)

    def _announce_calibration(self, clock_time: datetime) -> None:
        self._bus.off_clock(self._announce_calibration)
        if self._calibrated:
            return
        meta = _read_meta(self._event_dir)
        calibration = _calibration(meta.get("calibration"))
        if calibration is None:
            return
        north, rotation = meta.get("north_heading_deg"), meta.get("rotation_deg")
        if isinstance(north, (int, float)) and isinstance(rotation, (int, float)):
            calibration["northHeadingDeg"] = round((north - rotation) % 360.0, 2)
        self._bus.emit("trackCalibration", calibration, clock_time)

    @property
    def pending_work(self) -> bool:
        return not self._live and self._task is not None and not self._task.done()

    async def wait_pending(self) -> None:
        while self._task is not None and not self._task.done():
            await asyncio.wait([self._task])

    def _on_topic(self, topic: str, data) -> None:
        if not isinstance(data, dict):
            return
        self._received[topic] = data
        self._start()

    def _latest(self) -> tuple[list, str]:
        parts = [self._received[t] for t in TOPICS]
        return parts, hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()

    def _start(self) -> None:
        if len(self._received) < len(TOPICS) or (self._task is not None and not self._task.done()):
            return
        parts, digest = self._latest()
        if digest == self._attempted:
            return
        self._attempted = digest
        if (self._event_dir / "trackMap.svg").exists() and _read_meta(self._event_dir).get(
                "track_data_digest") == digest:
            return
        self._task = asyncio.get_running_loop().create_task(self._build(parts, digest))
        self._task.add_done_callback(self._build_ended)

    def _build_ended(self, task: asyncio.Task) -> None:
        if not task.cancelled():
            self._start()

    async def _build(self, parts: list, digest: str) -> None:
        await self._tell_clients("building")
        delays = list(RETRY_DELAYS_S) if self._live else []
        about = {"event": f"{self._event_dir.parent.name} {self._event_dir.name}",
                 "document": str(parts[0].get("url")), "log": logger}
        while True:
            try:
                source, sectors, corners = parts
                await asyncio.to_thread(build_files, self._event_dir, source, sectors, corners, digest)
                break
            except DownloadError as exc:
                parse_alerts.report("download", exc, exc_info=not delays, **about)
                if delays:
                    delay = delays.pop(0)
                    logger.warning("TrackDataProcessor: %s, next try in %s s", exc, delay)
                    await asyncio.sleep(delay)
                    if self._latest()[1] != digest:
                        return
                    continue
            except Exception as exc:
                parse_alerts.report(getattr(exc, "pdf_stage", "write"), exc, exc_info=True, **about)
            await self._tell_clients("failed")
            return
        logger.info("TrackDataProcessor: track map built for %s", self._event_dir)
        await self._tell_clients("idle")

    async def _tell_clients(self, state: str) -> None:
        try:
            from app import main as app_main
            year, cache_key = int(self._event_dir.parent.name), self._event_dir.name
            await app_main._emit_track_map_build_state(year, cache_key, state)
            if state == "idle":
                await app_main._emit_track_map_ready(year, cache_key)
        except Exception:
            logger.warning("TrackDataProcessor: could not tell clients (%s)", state, exc_info=True)
