"""Stream normalizer."""

from __future__ import annotations

import base64
import bisect
import json
import logging
import time as _time_module
import zlib
from time import perf_counter_ns as _perf_ns
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Callable, Optional

from app.processing.file_reader import RawLine, _parse_timestamp
from app.processing.latency_probe import probe as _probe

logger = logging.getLogger(__name__)

SYNTHETIC_TOPICS = {"_SessionEnd", "_Reconnect", "_ReconnectEnd"}

REFERENCE_TOPIC = "ExtrapolatedClock"

STALE_CLOCK_THRESHOLD_S = 60.0
PROVISIONAL_STREAM_LAG_S = 2.2
STALE_SAMPLE_AGE = timedelta(minutes=10)

_DEFAULT_COMPRESSED_TOPICS = frozenset({"CarData.z", "Position.z"})
_DEFAULT_ACCUMULATING_ARRAY_TOPICS = frozenset({"RaceControlMessages", "SessionData"})

REORDER_FALLBACK_WINDOW = timedelta(seconds=1.5)

FAMILIES = ("cardata", "position", "nonz")

DEFAULT_WALL_CLOCK_BACKSTOP_S = 5.0


def decompress_z_data(data: str) -> Any:
    """Decompress z data."""
    decoded = base64.b64decode(data)
    decompressed = zlib.decompress(decoded, -zlib.MAX_WBITS)
    return json.loads(decompressed)


def split_z_entries(topic: str, data: Any) -> list[tuple[Optional[str], Any]]:
    """Split z entries."""
    if topic == "CarData.z" and isinstance(data, dict) and "Entries" in data:
        result = []
        for entry in data["Entries"]:
            utc = entry.get("Utc")
            if utc:
                result.append((utc, {"Entries": [entry]}))
        return result if result else [(None, data)]

    if topic == "Position.z" and isinstance(data, dict) and "Position" in data:
        result = []
        for pos in data["Position"]:
            ts = pos.get("Timestamp")
            if ts:
                result.append((ts, {"Position": [pos]}))
        return result if result else [(None, data)]

    return [(None, data)]


def _z_entry_driver_nums(topic: str, entry_data: Any) -> list[str]:
    """Z entry driver nums."""
    if not isinstance(entry_data, dict):
        return []
    if topic == "CarData.z":
        entries = entry_data.get("Entries")
        if not isinstance(entries, list):
            return []
        nums: list[str] = []
        for entry in entries:
            cars = entry.get("Cars") if isinstance(entry, dict) else None
            if isinstance(cars, dict):
                nums.extend(str(n) for n in cars)
        return nums
    if topic == "Position.z":
        snaps = entry_data.get("Position")
        if not isinstance(snaps, list):
            return []
        nums = []
        for snap in snaps:
            entries = snap.get("Entries") if isinstance(snap, dict) else None
            if isinstance(entries, dict):
                nums.extend(str(n) for n in entries)
        return nums
    return []


@dataclass
class NormalizedMessage:
    """Normalized message."""
    topic: str
    data: Any
    envelope_ts: datetime
    utc_timestamp: datetime
    offset_ms: Optional[int]
    probe_tag: Optional[int] = None


def _entry_index_keys(topic: str, data: Any) -> Optional[dict[str, Any]]:
    """Entry index keys."""
    if not isinstance(data, dict):
        return None
    if topic == "RaceControlMessages":
        section = data.get("Messages")
        return _as_keyed_dict(section)
    if topic == "SessionData":
        sections: dict[str, dict[str, Any]] = {}
        for key in ("Series", "StatusSeries"):
            section = data.get(key)
            keyed = _as_keyed_dict(section)
            if keyed is not None:
                sections[key] = keyed
        return sections if sections else None
    return None


def _as_keyed_dict(section: Any) -> Optional[dict[str, Any]]:
    if isinstance(section, dict):
        return section
    if isinstance(section, list):
        return {str(i): entry for i, entry in enumerate(section)}
    return None


def _rebuild_cumulative_payload(topic: str, original: Any, kept: dict[str, Any]) -> Any:
    """Rebuild cumulative payload."""
    if topic == "RaceControlMessages":
        return {"Messages": kept}
    if topic == "SessionData":
        return dict(kept)
    return original


def _sort_key(key: str):
    """Sort key."""
    try:
        return (0, int(key))
    except (TypeError, ValueError):
        return (1, key)


class StreamNormalizer:

    def __init__(self, *,
                 wall_clock_backstop_s: Optional[float] = DEFAULT_WALL_CLOCK_BACKSTOP_S,
                 accumulating_array_topics: Optional[frozenset] = None,
                 compressed_topics: Optional[frozenset] = None,
                 _now: Optional[Callable[[], float]] = None,
                 arrival_listener: Optional[Callable[[str, str, float], None]] = None):
        self._arrival_listener = arrival_listener
        self._accumulating_array_topics = (
            accumulating_array_topics if accumulating_array_topics is not None
            else _DEFAULT_ACCUMULATING_ARRAY_TOPICS
        )
        self._compressed_topics = (
            compressed_topics if compressed_topics is not None
            else _DEFAULT_COMPRESSED_TOPICS
        )
        self._stream_lag: timedelta = timedelta(0)
        self._stream_lag_locked: bool = False
        self._reference_utc: Optional[datetime] = None

        self._buffer: list[tuple[datetime, str, str, Any, datetime, float, Optional[int]]] = []
        self._family_count: dict[str, int] = {f: 0 for f in FAMILIES}
        self._family_max_ts: dict[str, Optional[datetime]] = {f: None for f in FAMILIES}
        self._max_source_ts: Optional[datetime] = None

        self._wall_clock_backstop_s = wall_clock_backstop_s
        self._now: Callable[[], float] = _now or _time_module.monotonic

        self._dedup_enabled: bool = True

        self._last_emitted_json: dict[str, str] = {}
        self._last_index_key: dict[Any, tuple[Any, Any]] = {}
        self._z_last_ts: dict[str, datetime] = {}

        self._counters: dict[str, dict[str, int]] = {}

    def set_reference(self, utc: datetime) -> None:
        """Set reference."""
        self._reference_utc = utc

    def set_dedup_enabled(self, enabled: bool) -> None:
        """Set dedup enabled."""
        self._dedup_enabled = enabled

    def set_arrival_listener(
        self, listener: Optional[Callable[[str, str, float], None]]
    ) -> None:
        """Set arrival listener."""
        self._arrival_listener = listener

    @property
    def counters(self) -> dict[str, dict[str, int]]:
        return self._counters

    @property
    def stream_lag_s(self) -> float:
        return self._stream_lag.total_seconds()

    @property
    def reference_utc(self) -> Optional[datetime]:
        return self._reference_utc

    async def normalize(self, lines: AsyncIterator[RawLine]) -> AsyncIterator[NormalizedMessage]:
        async for line in lines:
            for msg in self.process_line(line):
                yield msg

    def process_line(self, line: RawLine) -> list[NormalizedMessage]:
        """Process line."""
        if _probe.enabled:
            _probe.begin_line()
            try:
                return self._process_line_impl(line)
            finally:
                _probe.end_line()
        return self._process_line_impl(line)

    def _process_line_impl(self, line: RawLine) -> list[NormalizedMessage]:
        topic = line.topic

        if topic in SYNTHETIC_TOPICS:
            return []

        if topic in self._compressed_topics:
            return self._process_z(line)

        return self._process_generic(line)

    def _extract_ec_payload_ts(self, data: Any) -> Optional[datetime]:
        if not isinstance(data, dict):
            return None
        raw = data.get("Utc")
        if not raw:
            return None
        return _parse_timestamp(raw)

    def _process_generic(self, line: RawLine) -> list[NormalizedMessage]:
        candidate_stream_lag = self._stream_lag
        lockable = line.topic == REFERENCE_TOPIC and not self._stream_lag_locked
        stale = False
        if lockable:
            payload_ts = self._extract_ec_payload_ts(line.data)
            if payload_ts is not None:
                candidate_stream_lag = line.envelope_ts - payload_ts
                lockable = abs(candidate_stream_lag.total_seconds()) <= STALE_CLOCK_THRESHOLD_S
                stale = not lockable

        utc_ts = line.envelope_ts - candidate_stream_lag
        if lockable:
            self._stream_lag = candidate_stream_lag
            self._stream_lag_locked = True
        elif stale:
            self._stream_lag = timedelta(seconds=PROVISIONAL_STREAM_LAG_S)

        data = line.data
        if self._dedup_enabled:
            if line.topic in self._accumulating_array_topics:
                data = self._dedup_cumulative(line.topic, data)
                if data is None:
                    self._bump(line.topic, "dedup_suppressed")
                    return []
            else:
                if self._dedup_singleton(line.topic, data):
                    self._bump(line.topic, "dedup_suppressed")
                    return []

        if line.topic == "Heartbeat":
            if self._arrival_listener is not None:
                self._arrival_listener(line.topic, "", self._now())
            released = self._release_cascade(extra_clock_ts=utc_ts)
            msg = self._stamp(line.topic, data, line.envelope_ts, utc_ts)
            if _probe.enabled:
                msg.probe_tag = _probe.on_direct(line.topic)
                _probe.on_release_ts(int(utc_ts.timestamp() * 1_000_000_000))
            self._bump(line.topic, "forwarded")
            return released + [msg]

        self._insert("nonz", utc_ts, line.topic, data, line.envelope_ts)
        return self._release_cascade()

    def _process_z(self, line: RawLine) -> list[NormalizedMessage]:
        if not isinstance(line.data, str):
            return []
        try:
            decompressed = decompress_z_data(line.data)
        except Exception:
            logger.debug(f"StreamNormalizer: failed to decompress {line.topic}")
            return []

        which = "cardata" if line.topic == "CarData.z" else "position"

        for payload_ts_str, entry_data in split_z_entries(line.topic, decompressed):
            utc_ts = _parse_timestamp(payload_ts_str) if payload_ts_str else None
            if utc_ts is None:
                utc_ts = line.envelope_ts

            if line.envelope_ts - utc_ts > STALE_SAMPLE_AGE:
                self._bump(line.topic, "stale_dropped")
                continue

            if self._dedup_enabled and payload_ts_str is not None:
                last_ts = self._z_last_ts.get(line.topic)
                if last_ts is not None and utc_ts <= last_ts:
                    self._bump(line.topic, "dedup_suppressed")
                    continue
                self._z_last_ts[line.topic] = utc_ts

            arrival_wall = self._insert(which, utc_ts, line.topic, entry_data, line.envelope_ts)

            if self._arrival_listener is not None:
                for num in _z_entry_driver_nums(line.topic, entry_data):
                    self._arrival_listener(line.topic, num, arrival_wall)

        return self._release_cascade()

    def _insert(self, family: str, utc_ts: datetime, topic: str, data: Any,
                envelope_ts: datetime) -> float:
        """Insert."""
        arrival_wall = self._now()
        tag = _probe.on_insert(topic) if _probe.enabled else None
        if self._max_source_ts is None or utc_ts > self._max_source_ts:
            self._max_source_ts = utc_ts
        entry = (utc_ts, family, topic, data, envelope_ts, arrival_wall, tag)
        bisect.insort(self._buffer, entry, key=lambda e: e[0])
        self._family_count[family] += 1
        current_max = self._family_max_ts[family]
        if current_max is None or utc_ts > current_max:
            self._family_max_ts[family] = utc_ts
        return arrival_wall

    def _global_max_ts(self) -> Optional[datetime]:
        """Global max ts."""
        maxes = [ts for ts in self._family_max_ts.values() if ts is not None]
        return max(maxes) if maxes else None

    def _releasable(self, utc_ts: datetime, family: str, arrival_wall: float,
                     extra_clock_ts: Optional[datetime] = None) -> bool:
        """Releasable."""
        if family in ("cardata", "position"):
            other = "position" if family == "cardata" else "cardata"
            if self._family_count[other] >= 1:
                return True
        else:
            if self._family_count["cardata"] >= 1 and self._family_count["position"] >= 1:
                return True

        global_max = self._global_max_ts()
        if extra_clock_ts is not None and (global_max is None or extra_clock_ts > global_max):
            global_max = extra_clock_ts
        if global_max is not None and global_max >= utc_ts + REORDER_FALLBACK_WINDOW:
            return True

        return self._now() - arrival_wall >= REORDER_FALLBACK_WINDOW.total_seconds()

    def _release_cascade(self, extra_clock_ts: Optional[datetime] = None) -> list[NormalizedMessage]:
        """Release cascade."""
        released: list[NormalizedMessage] = []
        while self._buffer and self._releasable(
                self._buffer[0][0], self._buffer[0][1], self._buffer[0][5], extra_clock_ts):
            _t0 = _perf_ns() if _probe.enabled else 0
            utc_ts, family, topic, data, envelope_ts, _arrival, _tag = self._buffer.pop(0)
            self._family_count[family] -= 1
            if self._family_count[family] == 0:
                self._family_max_ts[family] = None
            msg = self._stamp(topic, data, envelope_ts, utc_ts)
            msg.probe_tag = _tag
            released.append(msg)
            self._bump(topic, "forwarded")
            if _probe.enabled:
                _probe.add_release(_tag, _perf_ns() - _t0)
                _probe.on_release_ts(int(utc_ts.timestamp() * 1_000_000_000))
                _probe.set_release_lag(_tag, int(
                    (self._max_source_ts - utc_ts).total_seconds() * 1000))
        return released

    def flush(self) -> list[NormalizedMessage]:
        """Flush."""
        released = []
        for utc_ts, _family, topic, data, envelope_ts, _arrival, _tag in self._buffer:
            msg = self._stamp(topic, data, envelope_ts, utc_ts)
            msg.probe_tag = _tag
            released.append(msg)
            if _probe.enabled:
                _probe.on_release_ts(int(utc_ts.timestamp() * 1_000_000_000))
                _probe.set_release_lag(_tag, int(
                    (self._max_source_ts - utc_ts).total_seconds() * 1000))
        for _utc_ts, _family, topic, *_rest in self._buffer:
            self._bump(topic, "forwarded")
        self._buffer = []
        self._family_count = {f: 0 for f in FAMILIES}
        self._family_max_ts = {f: None for f in FAMILIES}
        return released

    def poll_wall_clock_backstop(self) -> list[NormalizedMessage]:
        """Poll wall clock backstop."""
        if self._wall_clock_backstop_s is None or not self._buffer:
            return []
        now = self._now()
        released: list[NormalizedMessage] = []
        remaining: list[tuple[datetime, str, str, Any, datetime, float, Optional[int]]] = []
        for entry in self._buffer:
            utc_ts, family, topic, data, envelope_ts, arrival_wall, _tag = entry
            if now - arrival_wall >= self._wall_clock_backstop_s:
                msg = self._stamp(topic, data, envelope_ts, utc_ts)
                msg.probe_tag = _tag
                released.append(msg)
                self._bump(topic, "forwarded")
                if _probe.enabled:
                    _probe.on_release_ts(int(utc_ts.timestamp() * 1_000_000_000))
            else:
                remaining.append(entry)
        self._buffer = remaining
        self._family_count = {f: 0 for f in FAMILIES}
        self._family_max_ts = {f: None for f in FAMILIES}
        for utc_ts, family, *_rest in self._buffer:
            self._family_count[family] += 1
            current_max = self._family_max_ts[family]
            if current_max is None or utc_ts > current_max:
                self._family_max_ts[family] = utc_ts
        return released

    def _stamp(self, topic: str, data: Any, envelope_ts: datetime, utc_ts: datetime) -> NormalizedMessage:
        if self._reference_utc is None:
            self._reference_utc = utc_ts
        offset_ms = int((utc_ts - self._reference_utc).total_seconds() * 1000)
        return NormalizedMessage(
            topic=topic, data=data, envelope_ts=envelope_ts,
            utc_timestamp=utc_ts, offset_ms=offset_ms,
        )

    def _dedup_singleton(self, topic: str, data: Any) -> bool:
        """Dedup singleton."""
        json_str = json.dumps(data, default=str, sort_keys=True)
        if self._last_emitted_json.get(topic) == json_str:
            return True
        self._last_emitted_json[topic] = json_str
        return False

    def _dedup_cumulative(self, topic: str, data: Any) -> Optional[Any]:
        """Dedup cumulative."""
        keyed = _entry_index_keys(topic, data)
        if keyed is None:
            return None if self._dedup_singleton(topic, data) else data

        if topic == "SessionData":
            return self._dedup_cumulative_sessiondata(data, keyed)

        watermark, watermark_entry = self._last_index_key.get(topic, (None, None))
        kept, new_watermark, new_watermark_entry = self._filter_cumulative_entries(
            topic, keyed, watermark, watermark_entry
        )
        if new_watermark is not None:
            self._last_index_key[topic] = (new_watermark, new_watermark_entry)

        if not kept:
            return None
        return _rebuild_cumulative_payload(topic, data, kept)

    def _dedup_cumulative_sessiondata(
        self, original_data: Any, sections: dict[str, dict[str, Any]]
    ) -> Optional[Any]:
        """Dedup cumulative sessiondata."""
        kept_sections: dict[str, dict[str, Any]] = {}
        for section_name, section_keyed in sections.items():
            watermark_key = ("SessionData", section_name)
            watermark, watermark_entry = self._last_index_key.get(watermark_key, (None, None))
            kept, new_watermark, new_watermark_entry = self._filter_cumulative_entries(
                f"SessionData.{section_name}", section_keyed, watermark, watermark_entry
            )
            if new_watermark is not None:
                self._last_index_key[watermark_key] = (new_watermark, new_watermark_entry)
            if kept:
                kept_sections[section_name] = kept

        if not kept_sections:
            return None
        return _rebuild_cumulative_payload("SessionData", original_data, kept_sections)

    def _filter_cumulative_entries(
        self,
        log_label: str,
        keyed: dict[str, Any],
        watermark: Any,
        watermark_entry: Any,
    ) -> tuple[dict[str, Any], Any, Any]:
        """Filter cumulative entries."""
        if watermark is not None:
            resent_watermark_entry = keyed.get(str(watermark))
            if resent_watermark_entry is not None and resent_watermark_entry != watermark_entry:
                logger.warning(
                    f"StreamNormalizer: {log_label} watermark entry {watermark!r} changed on "
                    f"resend — expected byte-identical, got a different payload. "
                    f"Proceeding with the high-water-mark filter anyway."
                )

        kept: dict[str, Any] = {}
        new_watermark = watermark
        new_watermark_entry = watermark_entry
        for key, entry in sorted(keyed.items(), key=lambda kv: _sort_key(kv[0])):
            if watermark is not None and _sort_key(key) <= _sort_key(str(watermark)):
                continue
            kept[key] = entry
            if new_watermark is None or _sort_key(key) > _sort_key(str(new_watermark)):
                new_watermark = key
                new_watermark_entry = entry

        return kept, new_watermark, new_watermark_entry

    def _bump(self, topic: str, key: str) -> None:
        counters = self._counters.setdefault(
            topic, {"forwarded": 0, "dedup_suppressed": 0}
        )
        counters[key] = counters.get(key, 0) + 1
