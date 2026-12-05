"""Preprocessor."""

import asyncio
import hashlib
import logging
import os
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

_PROC_VERSION: Optional[str] = None


def _log_flush_task_exception(task: "asyncio.Task") -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("buffer flush task failed", exc_info=exc)


def processor_code_version() -> str:
    global _PROC_VERSION
    if _PROC_VERSION is None:
        h = hashlib.sha1()
        files = (sorted((Path(__file__).parent / "processors").glob("*.py"))
                 + [Path(__file__),
                    Path(__file__).parent / "stream_normalizer.py",
                    Path(__file__).parent / "file_reader.py",
                    Path(__file__).parent / "delta_model.py",
                    Path(__file__).parent / "normal_projection.py",
                    Path(__file__).parent / "weather_ingest.py",
                    Path(__file__).parent / "speed_integration.py"])
        for f in files:
            try:
                h.update(f.read_bytes())
            except OSError:
                pass
        _PROC_VERSION = h.hexdigest()[:16]
    return _PROC_VERSION

import json as _json

from app import analysis
from app.config import DATA_DIR
from app.services import event_key_service
from app import lag_log, settings
from app.log_levels import VERBOSE
from app.processing import handler_profile, projection_stats, session_profile
from app.processing.database import SessionDatabase, transient_db_path
from app.processing.file_reader import read_jsonl, load_session_info_from_live_jsonl
from app.processing.stream_normalizer import StreamNormalizer, NormalizedMessage
from app.processing.message_bus import SessionMessageBus
from app.processing.weather_ingest import WeatherFeed
from app.processing.processors.base import Processor
from app.processing.processor_loader import ProcessorContext, load_processors

logger = logging.getLogger(__name__)

BUFFER_FLUSH_MESSAGES = 100
BUFFER_FLUSH_MS = 1000
YIELD_EVERY = 50
PROGRESS_EVERY = 2000
BASELINE_ROSTER_WAIT = timedelta(seconds=60)


INTERNAL_TOPICS = {"qualifyingPart"}
INTERNAL_TOPIC_PREFIXES = ("driverSectorLap:", "driverSegments:", "slowLap:")


TOPICS_CATALOG_FILE = DATA_DIR / "f1_signalr_topics.json"
TOPICS_SEED_FILE = Path(__file__).resolve().parents[2] / "docs" / "reference" / "f1_signalr_topics_seed.json"

_seed_categories_cache: Optional[dict] = None
_seed_accumulating_cache: Optional[dict] = None
_seed_compressed_cache: Optional[dict] = None


def _seed_entries() -> dict:
    try:
        data = _json.loads(TOPICS_SEED_FILE.read_text())
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError, OSError):
        return {}


RAW_F1_TOPICS: frozenset = frozenset(_seed_entries().keys())


def _seed_categories() -> dict:
    """Seed categories."""
    global _seed_categories_cache
    if _seed_categories_cache is None:
        _seed_categories_cache = {
            t: ("raceOnly" if v.get("raceOnly") is True
                else ("common" if v.get("raceOnly") is False else None))
            for t, v in _seed_entries().items() if isinstance(v, dict)
        }
    return _seed_categories_cache


def _seed_accumulating_flags() -> dict:
    """Seed accumulating flags."""
    global _seed_accumulating_cache
    if _seed_accumulating_cache is None:
        _seed_accumulating_cache = {
            t: bool(v.get("accumulatingArray", False))
            for t, v in _seed_entries().items() if isinstance(v, dict)
        }
    return _seed_accumulating_cache


def _seed_compressed_flags() -> dict:
    """Seed compressed flags."""
    global _seed_compressed_cache
    if _seed_compressed_cache is None:
        _seed_compressed_cache = {
            t: bool(v.get("compressed", False))
            for t, v in _seed_entries().items() if isinstance(v, dict)
        }
    return _seed_compressed_cache


def ensure_topics_catalog_initialized() -> None:
    """Ensure topics catalog initialized."""
    if TOPICS_CATALOG_FILE.exists():
        return
    seed = _seed_entries()
    catalog: dict[str, dict] = {}
    for topic, spec in seed.items():
        if not isinstance(spec, dict):
            continue
        race_only = spec.get("raceOnly")
        category = "raceOnly" if race_only is True else ("common" if race_only is False else None)
        catalog[topic] = {
            "status": "unseen",
            "listeners": [],
            "outputs": [],
            "captured": topic in RAW_F1_TOPICS,
            "lastSeen": "",
            "note": "",
            "category": category,
            "accumulatingArray": bool(spec.get("accumulatingArray", False)),
            "compressed": bool(spec.get("compressed", False)),
        }
    try:
        TOPICS_CATALOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOPICS_CATALOG_FILE.write_text(_json.dumps(catalog, indent=2, sort_keys=True))
    except OSError:
        logger.exception("Failed to initialize f1_signalr_topics.json from seed")


def get_accumulating_array_topics() -> frozenset:
    """Get accumulating array topics."""
    from app.processing.stream_normalizer import _DEFAULT_ACCUMULATING_ARRAY_TOPICS
    return _topics_with_flag("accumulatingArray", _DEFAULT_ACCUMULATING_ARRAY_TOPICS)


def get_compressed_topics() -> frozenset:
    """Get compressed topics."""
    from app.processing.stream_normalizer import _DEFAULT_COMPRESSED_TOPICS
    return _topics_with_flag("compressed", _DEFAULT_COMPRESSED_TOPICS)


def _topics_with_flag(flag: str, default: frozenset) -> frozenset:
    ensure_topics_catalog_initialized()
    try:
        data = _json.loads(TOPICS_CATALOG_FILE.read_text())
    except (FileNotFoundError, ValueError, OSError):
        return default
    if not isinstance(data, dict):
        return default
    return frozenset(t for t, v in data.items() if isinstance(v, dict) and v.get(flag) is True)


def _load_known_topics() -> tuple[set, bool]:
    """Load known topics."""
    ensure_topics_catalog_initialized()
    base = set(RAW_F1_TOPICS)
    try:
        data = _json.loads(TOPICS_CATALOG_FILE.read_text())
        if isinstance(data, dict):
            return base | set(data.keys()), False
        if isinstance(data, list):
            return base | set(data), False
        return base, True
    except (FileNotFoundError, ValueError, OSError):
        return base, True


def _parse_utc(s: str) -> Optional[datetime]:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError):
        return None


def _filter_payload_timestamps(topic: str, data: Any, cutoff: datetime) -> Optional[Any]:
    if not isinstance(data, dict):
        return data

    if topic == "RaceControlMessages":
        messages = data.get("Messages")
        if isinstance(messages, dict):
            filtered = {}
            for k, msg in messages.items():
                if isinstance(msg, dict):
                    utc = _parse_utc(msg.get("Utc", ""))
                    if utc and utc < cutoff:
                        continue
                filtered[k] = msg
            if not filtered:
                return None
            return {"Messages": filtered}
        elif isinstance(messages, list):
            filtered = []
            for m in messages:
                if not isinstance(m, dict):
                    filtered.append(m)
                    continue
                utc = _parse_utc(m.get("Utc", ""))
                if utc and utc < cutoff:
                    continue
                filtered.append(m)
            if not filtered:
                return None
            return {"Messages": filtered}

    elif topic == "SessionData":
        result = {}
        for key in ("Series", "StatusSeries"):
            section = data.get(key)
            if section is None:
                continue
            if isinstance(section, dict):
                filtered = {}
                for k, entry in section.items():
                    if isinstance(entry, dict):
                        utc = _parse_utc(entry.get("Utc", ""))
                        if utc and utc < cutoff:
                            continue
                    filtered[k] = entry
                if filtered:
                    result[key] = filtered
            elif isinstance(section, list):
                filtered = [e for e in section
                            if not isinstance(e, dict) or not _parse_utc(e.get("Utc", "")) or _parse_utc(e.get("Utc", "")) >= cutoff]
                if filtered:
                    result[key] = filtered
        return result if result else None

    return data


async def run_end_of_session_analysis(session_path: Path) -> None:
    if not analysis.runs_here():
        return
    try:
        from app.analysis.pecking_order import compute_and_save as _po_save
        await asyncio.to_thread(_po_save, session_path)
    except Exception:
        logger.exception("Pecking-order analysis failed")
    try:
        from app.analysis.pit_loss_estimate import compute_and_save as _ple_save
        await asyncio.to_thread(_ple_save, session_path)
    except Exception:
        logger.exception("Pit-loss estimate analysis failed")
    try:
        from app.analysis.track_calibration import compute_and_save as _tc_save
        await asyncio.to_thread(_tc_save, session_path)
    except Exception:
        logger.exception("Track-calibration analysis failed")
    if Path(session_path).name != "Race":
        try:
            from app.analysis.position_timing import compute_and_save as _pt_save
            await asyncio.to_thread(_pt_save, session_path)
        except Exception:
            logger.exception("Position-timing analysis failed")
    try:
        from app.analysis.reference_laps import compute_and_save as _rl_save
        await asyncio.to_thread(_rl_save, session_path)
    except Exception:
        logger.exception("Reference-laps analysis failed")


class SessionPreProcessor:
    """Session pre processor."""

    def __init__(self, session_path: Path, session_type: str, *,
                 scheduled_start_utc: Optional[datetime] = None):
        self._session_path = session_path
        self._session_type = session_type
        try:
            self._year: Optional[int] = int(session_path.parent.parent.name)
        except ValueError:
            self._year = None

        self._db = SessionDatabase(session_path)
        self._bus = SessionMessageBus()
        self._handler_profile = handler_profile.HandlerProfile() if handler_profile.enabled() else None
        self._bus.profile = self._handler_profile
        self._profile = session_profile.create("_".join(session_path.parts[-2:]))
        self._cpu_start = time.process_time()
        self._processors: list[Processor] = []
        self._waiting: list[Processor] = []
        self.failed = False

        self._normalizer = StreamNormalizer(
            accumulating_array_topics=get_accumulating_array_topics(),
            compressed_topics=get_compressed_topics(),
        )

        self._output_buffer: list[tuple[int, str, str]] = []
        self._last_emitted: dict[str, str] = {}
        self._start_time: Optional[datetime] = None
        self._weather = WeatherFeed(session_path)
        self._committed_edge_ms = -(1 << 62)
        self._cutoff: Optional[datetime] = None
        self._baseline_ready_fired = False
        self._session_info_seen = False
        self._session_info_ts: Optional[datetime] = None
        self._driver_list_seen = False
        self._running = False
        self._message_count = 0
        self._last_flush_ms = 0
        self._latest_backstop_ts: Optional[datetime] = None

        self._stop_follow = asyncio.Event()
        self._db_lock = asyncio.Lock()
        self._caught_up_flush_task: Optional[asyncio.Task] = None

        self._known_topics, self._first_topic_run = _load_known_topics()
        self._checked_topics: set = set()
        self._unprocessed_seen: set = set()
        self._known_topics_dirty = False

        self._log_verbose = False
        self._log_debug = False
        self._log_mark = 0.0
        self._log_count = 0
        self._log_dropped = 0
        self._log_flushes: Counter = Counter()
        self._log_rows: Counter = Counter()

    @property
    def stream_lag_s(self) -> float:
        return self._normalizer.stream_lag_s

    async def run(
        self,
        tail_follow: bool = False,
        on_caught_up: Optional[Callable[[], None]] = None,
        on_baseline_ready: Optional[Callable[[], None]] = None,
        force: bool = False,
    ) -> None:
        self._running = True
        self._cpu_start = time.process_time()
        self._log_verbose = logger.isEnabledFor(VERBOSE)
        self._log_debug = logger.isEnabledFor(logging.DEBUG)
        self._log_mark = time.monotonic()
        self._log_count = self._message_count
        if self._profile:
            self._profile.start()
        if force and not tail_follow:
            base = self._db._db_path
            for suffix in ("", "-wal", "-shm"):
                base.with_name(base.name + suffix).unlink(missing_ok=True)
        self._db.open()

        async with self._db_lock:
            status = self._db.get_meta("status")
        if status == "complete" and not tail_follow and not force:
            logger.info(f"Session already processed: {self._session_path.name}")
            if on_baseline_ready:
                on_baseline_ready()
            return

        async with self._db_lock:
            self._db.reset()
            self._db.set_meta("status", "processing")
        self._weather = WeatherFeed(self._session_path)
        self._committed_edge_ms = -(1 << 62)

        self._start_track_map_build()

        if not self._session_type:
            session_info = load_session_info_from_live_jsonl(self._session_path)
            si_type = (session_info.get("Type") or "").lower()
            si_name = (session_info.get("Name") or "").lower()
            if "qualifying" in si_type or "qualifying" in si_name or "shootout" in si_type:
                self._session_type = "qualifying"
            elif si_type in ("race", "sprint"):
                self._session_type = "race"
            else:
                self._session_type = "practice"

        self._init_processors()
        self._bus.set_persist_sink(self._capture_output)

        last_ts = None
        self._latest_backstop_ts: Optional[datetime] = None
        backstop_task: Optional[asyncio.Task] = None

        try:
            def _on_caught_up():
                self._log_caught_up()
                self._caught_up_flush_task = asyncio.create_task(self._flush_buffer())
                self._caught_up_flush_task.add_done_callback(_log_flush_task_exception)
                if on_caught_up:
                    self._caught_up_flush_task.add_done_callback(lambda _t: on_caught_up())

            if tail_follow:
                backstop_task = asyncio.create_task(self._wall_clock_backstop_loop())
                await asyncio.sleep(0)

            prof = self._profile
            if prof:
                prof.loop_begin()
            async for msg in self._normalizer.normalize(read_jsonl(
                self._session_path,
                fast=not tail_follow,
                tail_follow=tail_follow,
                on_caught_up=_on_caught_up if tail_follow else None,
                stop_follow=self._stop_follow if tail_follow else None,
            )):
                if not self._running:
                    break

                if self._start_time is None:
                    self._start_time = msg.utc_timestamp
                    async with self._db_lock:
                        self._db.set_meta("start_time", msg.utc_timestamp.isoformat())
                    self._cutoff = msg.utc_timestamp - timedelta(hours=1)
                    logger.info(f"Universal gate opened at {msg.utc_timestamp}")

                if prof:
                    m = prof.mark()
                filtered = self._filter_message(msg)
                if prof:
                    prof.add("filter", m)
                if not filtered:
                    if self._log_verbose:
                        self._log_dropped += 1
                    continue

                self._message_count += 1
                last_ts = filtered.utc_timestamp
                offset_ms = filtered.offset_ms if filtered.offset_ms is not None else int(
                    (filtered.utc_timestamp - self._start_time).total_seconds() * 1000)

                if prof:
                    m = prof.mark()
                self._discover_topic(filtered.topic)
                self._bus.emit(filtered.topic, filtered.data, filtered.utc_timestamp)
                if prof:
                    prof.add("emit", m)
                for p in self._waiting:
                    if p.pending_work:
                        if prof:
                            m = prof.mark()
                        if self._log_verbose:
                            logger.log(VERBOSE, "Processor %s: waiting for pending work", type(p).__name__)
                        await p.wait_pending()
                        if self._log_verbose:
                            logger.log(VERBOSE, "Processor %s: pending work done", type(p).__name__)
                        if prof:
                            prof.add("calibration_wait", m)

                if (not self._baseline_ready_fired
                        and self._session_info_seen
                        and filtered.utc_timestamp > self._session_info_ts
                        and (self._driver_list_seen
                             or filtered.utc_timestamp - self._session_info_ts > BASELINE_ROSTER_WAIT)):
                    self._baseline_ready_fired = True
                    if self._log_verbose:
                        logger.log(VERBOSE, "Baseline gate: ready at message %d (%s)", self._message_count,
                                   "driver list seen" if self._driver_list_seen else "roster wait elapsed")
                    await self._flush_buffer()
                    self._last_flush_ms = offset_ms
                    if on_baseline_ready:
                        on_baseline_ready()
                elif (self._message_count % BUFFER_FLUSH_MESSAGES == 0
                        or offset_ms - self._last_flush_ms >= BUFFER_FLUSH_MS):
                    if self._log_verbose:
                        self._log_flushes["batch size" if self._message_count % BUFFER_FLUSH_MESSAGES == 0
                                          else "time interval"] += 1
                    await self._flush_buffer()
                    self._last_flush_ms = offset_ms

                if self._message_count % YIELD_EVERY == 0:
                    if self._log_verbose:
                        self._log_pipeline_summary()
                    await asyncio.sleep(0)

                if self._message_count % PROGRESS_EVERY == 0:
                    logger.info(f"Pre-processing progress: {self._message_count} messages, offset {offset_ms} ms, "
                                f"{self._session_path.name}")

            if prof:
                prof.loop_end()
                m = prof.mark()
            if backstop_task is not None:
                backstop_task.cancel()
                try:
                    await backstop_task
                except asyncio.CancelledError:
                    pass
                backstop_task = None
            if self._latest_backstop_ts is not None and (
                    last_ts is None or self._latest_backstop_ts > last_ts):
                last_ts = self._latest_backstop_ts

            for msg in self._normalizer.flush():
                if not self._running:
                    break
                if self._start_time is None:
                    self._start_time = msg.utc_timestamp
                    async with self._db_lock:
                        self._db.set_meta("start_time", msg.utc_timestamp.isoformat())
                    self._cutoff = msg.utc_timestamp - timedelta(hours=1)
                    logger.info(f"Universal gate opened at {msg.utc_timestamp} (via flush)")
                ts = self._emit_flushed_message(msg)
                if ts is not None and (last_ts is None or ts > last_ts):
                    last_ts = ts

            if self._start_time is not None:
                last_dt = last_ts or self._start_time
                for p in self._processors:
                    try:
                        if self._log_verbose:
                            logger.log(VERBOSE, "Processor %s: session end", type(p).__name__)
                        p.on_session_end(last_dt)
                    except Exception:
                        logger.exception("Processor %s on_session_end failed", type(p).__name__)

            await self._flush_buffer()
            await self._flush_buffer()
            if self._log_verbose:
                self._log_pipeline_summary(force=True)

            if (self._start_time is not None and not self._baseline_ready_fired
                    and self._message_count > 0):
                self._baseline_ready_fired = True
                if on_baseline_ready:
                    on_baseline_ready()

            self._weather.drop_remaining()

            async with self._db_lock:
                if tail_follow:
                    self._weather.final_read(self._db)
                    self._weather.trim_past_edge(self._db)
                self._db.set_meta("status", "complete")
                self._db.set_meta("message_count", str(self._message_count))
                self._db.set_meta("processor_version", processor_code_version())
                for p in self._processors:
                    for key, value in p.session_meta().items():
                        self._db.set_meta(key, value)
                self._db.set_meta("normalizer_counters", _json.dumps(self._normalizer.counters))
                self._db.set_meta("stream_lag_final", str(self._normalizer.stream_lag_s))

            if prof:
                prof.add("session_end", m)
                m = prof.mark()
            await run_end_of_session_analysis(self._session_path)
            if prof:
                prof.add("analysis", m)

            logger.info(
                f"Pre-processing complete: {self._message_count} messages, "
                f"{self._session_path.name}"
            )

        except asyncio.CancelledError:
            logger.info(f"Pre-processing cancelled: {self._session_path.name}")
            raise
        except Exception:
            logger.exception(f"Pre-processing error: {self._session_path.name}")
            async with self._db_lock:
                self._db.set_meta("status", "error")
            self.failed = True
            raise
        finally:
            if backstop_task is not None and not backstop_task.done():
                backstop_task.cancel()
                try:
                    await backstop_task
                except asyncio.CancelledError:
                    pass
            if self._caught_up_flush_task is not None and not self._caught_up_flush_task.done():
                try:
                    await self._caught_up_flush_task
                except Exception:
                    pass
            handler_profile.report(
                self._handler_profile,
                self._session_path.name,
                self._message_count,
                time.process_time() - self._cpu_start,
            )
            projection_stats.report_final()
            if self._profile:
                self._profile.finish(self._message_count, transient_db_path(self._session_path))

    def _start_track_map_build(self) -> None:
        event_dir = self._session_path.parent
        if settings.fed_by_ds() or (
                (event_dir / "trackMap.svg").exists() and (event_dir / "trackMetadata.json").exists()):
            return

        try:
            year = int(event_dir.parent.name)
        except ValueError:
            logger.warning(
                "Pre-processing: can't parse year from %s, skipping "
                "proactive track map build trigger", event_dir)
            return
        cache_key = event_dir.name
        event_name = None
        try:
            found = event_key_service.event_for_cache_key(year, cache_key)
            event_name = found["event_name"] if found else None
        except Exception:
            logger.exception(
                "Pre-processing: failed to resolve event_name for %s/%s",
                year, cache_key)
            return
        if event_name is None:
            logger.warning(
                "Pre-processing: no event_name resolves to cache_key %s in "
                "%s, skipping proactive track map build trigger", cache_key, year)
            return

        from app import main as app_main
        app_main.request_track_map_build_on_session_open(year, event_name, cache_key)
        logger.info(
            "Pre-processing: track map missing for %s, build requested in the "
            "background; reading messages now", event_dir)

    async def _wall_clock_backstop_loop(self) -> None:
        interval_s = 5.0
        while self._running:
            await asyncio.sleep(interval_s)
            try:
                released = self._normalizer.poll_wall_clock_backstop()
            except Exception:
                logger.exception("StreamNormalizer wall-clock backstop poll failed")
                continue
            if not released:
                continue
            if self._start_time is None:
                continue
            if logger.isEnabledFor(VERBOSE):
                logger.log(VERBOSE, "Flush decision: wall-clock backstop released %d messages", len(released))
            for msg in released:
                ts = self._emit_flushed_message(msg)
                if ts is not None and (self._latest_backstop_ts is None
                                        or ts > self._latest_backstop_ts):
                    self._latest_backstop_ts = ts
            await self._flush_buffer()

    def _log_caught_up(self) -> None:
        if logger.isEnabledFor(VERBOSE):
            logger.log(VERBOSE, "Flush decision: caught up with the capture, flushing %d rows",
                       len(self._output_buffer))

    def _log_pipeline_summary(self, force: bool = False) -> None:
        now = time.monotonic()
        elapsed = now - self._log_mark
        if elapsed < 1.0 and not force:
            return
        logger.log(VERBOSE, "Flush decisions in the last %.1f s: %d at batch size, %d at time interval; "
                   "%d messages dropped by the gate", elapsed, self._log_flushes["batch size"],
                   self._log_flushes["time interval"], self._log_dropped)
        if self._log_debug:
            logger.debug("Pre-processing rate: %.0f messages/s, queue depth %d rows",
                         (self._message_count - self._log_count) / max(elapsed, 0.001), len(self._output_buffer))
            logger.debug("Processor output rows in the last %.1f s: %s", elapsed,
                         ", ".join(f"{k}={v}" for k, v in sorted(self._log_rows.items())) or "none")
        self._log_mark = now
        self._log_count = self._message_count
        self._log_dropped = 0
        self._log_flushes.clear()
        self._log_rows.clear()

    def _emit_flushed_message(self, msg: NormalizedMessage) -> Optional[datetime]:
        filtered = self._filter_message(msg)
        if not filtered:
            if self._log_verbose:
                self._log_dropped += 1
            return None
        self._message_count += 1
        self._discover_topic(filtered.topic)
        self._bus.emit(filtered.topic, filtered.data, filtered.utc_timestamp)
        return filtered.utc_timestamp

    def _filter_message(self, msg: NormalizedMessage) -> Optional[NormalizedMessage]:
        """Filter message."""
        if self._cutoff is None:
            return msg

        if msg.utc_timestamp.tzinfo is None:
            msg_utc = msg.utc_timestamp.replace(tzinfo=timezone.utc)
        else:
            msg_utc = msg.utc_timestamp
        cutoff_aware = self._cutoff if self._cutoff.tzinfo else self._cutoff.replace(tzinfo=timezone.utc)

        if msg_utc < cutoff_aware:
            return None

        if msg.topic in ("RaceControlMessages", "SessionData"):
            filtered_data = _filter_payload_timestamps(msg.topic, msg.data, cutoff_aware)
            if filtered_data is None:
                return None
            return NormalizedMessage(topic=msg.topic, data=filtered_data,
                                      envelope_ts=msg.envelope_ts,
                                      utc_timestamp=msg.utc_timestamp,
                                      offset_ms=msg.offset_ms)

        return msg

    async def stop(self) -> None:
        self._running = False
        self._stop_follow.set()

    def close(self) -> None:
        for p in self._processors:
            p.close()
        self._persist_known_topics(force=True)
        self._db.close()

    def _init_processors(self) -> None:
        context = ProcessorContext(self._bus, self._session_type, self._session_path, self._year)
        self._processors = load_processors(context)
        self._waiting = [p for p in self._processors if type(p).pending_work is not Processor.pending_work]
        for p in self._processors:
            p.skip_animations = True
            p.subscribe()
        self._bus.on("sessionInfo", self._on_session_info)
        self._bus.on("driverList", self._on_driver_list)

    def _on_session_info(self, data: Any, clock_time: datetime) -> None:
        if not self._session_info_seen:
            self._session_info_seen = True
            self._session_info_ts = clock_time

    def _on_driver_list(self, data: Any, clock_time: datetime) -> None:
        self._driver_list_seen = True

    def _discover_topic(self, topic: str) -> None:
        """Discover topic."""
        if topic in self._checked_topics:
            return
        self._checked_topics.add(topic)
        processed = self._bus.has_subscriber(topic)
        if not processed:
            self._unprocessed_seen.add(topic)
        if topic in self._known_topics:
            return

        self._known_topics.add(topic)
        self._known_topics_dirty = True
        self._persist_known_topics()
        if self._first_topic_run:
            return
        if processed:
            logger.info(f"Topic discovery: new topic '{topic}' (already handled)")
            return
        logger.info(
            f"Topic discovery: new unprocessed topic '{topic}': no processor "
            f"handles it ({self._session_path.name})"
        )

    def _session_rel(self) -> str:
        """Session rel."""
        try:
            from app.config import CACHE_DIR
            return str(self._session_path.relative_to(CACHE_DIR))
        except (ValueError, OSError):
            return self._session_path.name

    def _persist_known_topics(self, force: bool = False) -> None:
        """Persist known topics."""
        if not (self._known_topics_dirty or force):
            return
        try:
            prev = {}
            if TOPICS_CATALOG_FILE.exists():
                try:
                    loaded = _json.loads(TOPICS_CATALOG_FILE.read_text())
                    if isinstance(loaded, dict):
                        prev = loaded
                except (ValueError, OSError):
                    pass

            raw = set(RAW_F1_TOPICS)
            sess = self._session_rel()

            listeners: dict[str, list] = {}
            for topic, handlers in self._bus.subscriptions().items():
                if topic == "*":
                    continue
                names = sorted({
                    type(getattr(h, "__self__", None)).__name__
                    for h in handlers if getattr(h, "__self__", None) is not None
                })
                if names:
                    listeners[topic] = names

            topics = raw | set(listeners) | set(self._known_topics)
            catalog: dict[str, dict] = {}
            for topic in sorted(topics):
                if topic == "*":
                    continue
                seen = topic in self._checked_topics
                if topic in listeners:
                    status = "subscribed"
                elif seen or topic in self._known_topics:
                    status = "received"
                else:
                    status = "unseen"
                p = prev.get(topic, {}) if isinstance(prev.get(topic), dict) else {}
                last_seen = max(sess, p.get("lastSeen", "")) if seen else p.get("lastSeen", "")
                category = p.get("category") if "category" in p else _seed_categories().get(topic)
                accumulating_array = (
                    p.get("accumulatingArray") if "accumulatingArray" in p
                    else _seed_accumulating_flags().get(topic, False)
                )
                compressed = (
                    p.get("compressed") if "compressed" in p
                    else _seed_compressed_flags().get(topic, False)
                )
                catalog[topic] = {
                    "status": status,
                    "listeners": listeners.get(topic, []),
                    "outputs": sorted({o.split(":")[0] for o in self._bus._io_outputs.get(topic, [])}),
                    "captured": topic in raw,
                    "lastSeen": last_seen,
                    "note": p.get("note", ""),
                    "category": category,
                    "accumulatingArray": bool(accumulating_array),
                    "compressed": bool(compressed),
                }

            TOPICS_CATALOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            TOPICS_CATALOG_FILE.write_text(_json.dumps(catalog, indent=2, sort_keys=True))
            self._known_topics_dirty = False
        except OSError:
            logger.exception("Failed to persist topic catalog")

    def _output_offset_ms(self, topic: str, clock_time: datetime) -> int | None:
        if topic in RAW_F1_TOPICS:
            return None
        if topic.startswith("~"):
            return None
        if topic in INTERNAL_TOPICS or topic.startswith(INTERNAL_TOPIC_PREFIXES):
            return None
        if self._start_time is None:
            return None
        return int((clock_time - self._start_time).total_seconds() * 1000)

    def _capture_output(self, topic: str, data: Any, clock_time: datetime) -> None:
        """Capture output."""
        offset_ms = self._output_offset_ms(topic, clock_time)
        if offset_ms is None:
            return

        json_str = _json.dumps(data, default=str)
        if self._last_emitted.get(topic) == json_str:
            return
        self._last_emitted[topic] = json_str
        self._output_buffer.append((offset_ms, topic, json_str))

    async def _flush_buffer(self) -> None:
        prof = self._profile
        if prof is None:
            await self._flush_buffer_locked()
            return
        m = prof.mark()
        try:
            await self._flush_buffer_locked()
        finally:
            prof.add("flush", m)

    def _save_messages(self, buffer: list) -> None:
        prof = self._profile
        if prof is None:
            self._db.save_messages(buffer)
            return
        m = prof.mark()
        try:
            self._db.save_messages(buffer)
        finally:
            prof.add("db_write", m)

    async def _flush_buffer_locked(self) -> None:
        async with self._db_lock:
            if not self._output_buffer:
                return
            buffer, self._output_buffer = self._output_buffer, []
            if self._log_debug:
                self._log_rows.update(topic.split(":", 1)[0] for _offset, topic, _data in buffer)
            save = asyncio.ensure_future(asyncio.to_thread(self._save_messages, buffer))
            try:
                await asyncio.shield(save)
            except asyncio.CancelledError:
                await asyncio.wait([save])
                if not save.cancelled():
                    save.exception()
                raise
            if lag_log.enabled():
                for offset, topic, _data in buffer:
                    if lag_log.tracked(topic, offset):
                        lag_log.record("db", topic, None, key=offset, ao=offset)
            if self._start_time is None:
                return
            self._committed_edge_ms = max(
                self._committed_edge_ms, max(offset for offset, _topic, _data in buffer))
            self._weather.release(self._db, self._committed_edge_ms)
