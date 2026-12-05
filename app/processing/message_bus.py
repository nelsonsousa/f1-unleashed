"""Message bus."""

import logging
from datetime import datetime
from typing import Any, Callable

logger = logging.getLogger(__name__)

Handler = Callable[..., None]

_WILDCARD = "*"
_TOPIC = 0
_CLOCK = 1
_TAP = 2


class _Sub:
    __slots__ = ("kind", "key", "parts", "handler", "priority", "seq", "last")

    def __init__(self, kind, key, parts, handler, priority, seq):
        self.kind = kind
        self.key = key
        self.parts = parts
        self.handler = handler
        self.priority = priority
        self.seq = seq
        self.last = None


def normalise(topic: str) -> tuple:
    """Normalise."""
    parts = []
    for part in topic.split(":"):
        if part == _WILDCARD:
            break
        if part == "":
            raise ValueError(f"empty component in subscription '{topic}'")
        parts.append(part)
    if not parts:
        raise ValueError("wildcard subscriptions are not accepted: name the topic "
                         "(for example 'driverStatus')")
    return tuple(parts)


class SessionMessageBus:
    """Session message bus."""

    def __init__(self):
        self._subs: dict[tuple, list[_Sub]] = {}
        self._extra: list[_Sub] = []
        self._seq = 0
        self._cache: dict[str, tuple] = {}
        self._persist_sink: Callable[[str, Any, datetime], None] | None = None
        self._persist_only_sink: Callable[[str, Any, datetime], None] | None = None
        self._io_outputs: dict[str, set] = {}
        self._cur_input: str | None = None
        self.session_start: datetime | None = None
        self.profile = None

    def set_persist_sink(self, sink: Callable[[str, Any, datetime], None]) -> None:
        """Set persist sink."""
        self._persist_sink = sink

    def set_persist_only_sink(self, sink: Callable[[str, Any, datetime], None]) -> None:
        """Set persist only sink."""
        self._persist_only_sink = sink

    def on(self, topic: str, handler: Handler, priority: int = 0) -> None:
        """On."""
        parts = normalise(topic)
        self._seq += 1
        sub = _Sub(_TOPIC, parts, parts, handler, priority, self._seq)
        self._subs[parts] = self._subs.get(parts, []) + [sub]
        self._cache = {}

    def on_clock(self, handler: Callable[[datetime], None], priority: int = 1) -> None:
        """On clock."""
        self._add_extra(_CLOCK, handler, priority)

    def tap(self, handler: Callable[[str, Any, datetime], None], priority: int = 1) -> None:
        """Tap."""
        self._add_extra(_TAP, handler, priority)

    def _add_extra(self, kind: int, handler: Handler, priority: int) -> None:
        self._seq += 1
        self._extra = self._extra + [_Sub(kind, (), (), handler, priority, self._seq)]
        self._cache = {}

    def off(self, topic: str, handler: Handler) -> None:
        """Off."""
        parts = normalise(topic)
        current = self._subs.get(parts)
        if current:
            kept = [s for s in current if s.handler != handler]
            if len(kept) != len(current):
                self._subs[parts] = kept
                self._cache = {}

    def off_clock(self, handler: Callable[[datetime], None]) -> None:
        kept = [s for s in self._extra if not (s.kind == _CLOCK and s.handler == handler)]
        if len(kept) != len(self._extra):
            self._extra = kept
            self._cache = {}

    def emit(self, topic: str, data: Any, clock_time: datetime) -> None:
        """Emit."""
        self._dispatch_one(topic, data, clock_time)

    def emit_batch(self, items: list[tuple[str, Any]], clock_time: datetime) -> None:
        """Emit batch."""
        for topic, data in items:
            self._dispatch_one(topic, data, clock_time)

    def emit_persist_only(self, topic: str, data: Any, clock_time: datetime) -> None:
        """Emit persist only."""
        sink = self._persist_only_sink or self._persist_sink
        if sink is not None:
            sink(topic, data, clock_time)

    def _matching(self, topic: str) -> tuple:
        cached = self._cache.get(topic)
        if cached is not None:
            return cached
        parts = tuple(topic.split(":"))
        found = []
        for n in range(1, min(len(parts), 3) + 1):
            for sub in self._subs.get(parts[:n], ()):
                found.append((sub, parts[n:]))
        for sub in self._extra:
            found.append((sub, ()))
        found.sort(key=lambda item: (item[0].priority, item[0].seq))
        result = tuple(found)
        self._cache[topic] = result
        return result

    def _dispatch_one(self, topic: str, data: Any, clock_time: datetime) -> None:
        if self.session_start is None:
            self.session_start = clock_time
        if self._cur_input is not None and topic != self._cur_input:
            self._io_outputs.setdefault(self._cur_input, set()).add(topic)

        profile = self.profile
        for sub, rest in self._matching(topic):
            kind = sub.kind
            if kind == _CLOCK:
                last = sub.last
                if last is not None and clock_time <= last:
                    continue
                sub.last = clock_time
                args = (clock_time,)
            elif kind == _TAP:
                args = (topic, data, clock_time)
            else:
                args = rest + (data, clock_time)
            handler = sub.handler
            prev_input = self._cur_input
            if kind == _TOPIC and not rest:
                self._cur_input = topic
            try:
                if profile is None:
                    handler(*args)
                else:
                    profile.call(profile.key_for(handler), handler, *args)
            except Exception:
                logger.exception(f"Error in handler for topic '{topic}'")
                raise
            finally:
                self._cur_input = prev_input

        if self._persist_sink is not None:
            if profile is None:
                self._persist_sink(topic, data, clock_time)
            else:
                profile.call("persist_sink", self._persist_sink, topic, data, clock_time)

    def has_subscriber(self, topic: str) -> bool:
        """Has subscriber."""
        return any(sub.kind == _TOPIC for sub, _ in self._matching(topic))

    def subscriptions(self) -> dict:
        """Subscriptions."""
        return {":".join(k): [s.handler for s in v] for k, v in self._subs.items() if v}

    def clear(self) -> None:
        """Clear."""
        self._subs.clear()
        self._extra = []
        self._cache = {}

    @property
    def topic_count(self) -> int:
        """Topic count."""
        return sum(1 for subs in self._subs.values() if subs)
