"""Clock."""

from datetime import datetime, timedelta
from enum import Enum
from typing import Optional
import time


class ClockState(str, Enum):
    PAUSED = "paused"
    PLAYING = "playing"


class PlaybackClock:
    """Playback clock."""

    def __init__(self, start_time: datetime):
        self._start_time = start_time
        self._current_time = start_time
        self._state = ClockState.PAUSED
        self._speed = 1.0
        self._last_tick_real: Optional[float] = None

    @property
    def current_time(self) -> datetime:
        """Current time."""
        return self._current_time

    @property
    def display_time(self) -> datetime:
        """Display time."""
        return self._current_time

    @property
    def start_time(self) -> datetime:
        """Start time."""
        return self._start_time

    @property
    def offset_seconds(self) -> float:
        """Offset seconds."""
        return max(0.0, (self.display_time - self._start_time).total_seconds())

    @property
    def state(self) -> ClockState:
        return self._state

    @property
    def speed(self) -> float:
        return self._speed

    @speed.setter
    def speed(self, value: float):
        if self._state == ClockState.PLAYING and self._last_tick_real is not None:
            now = time.monotonic()
            elapsed = now - self._last_tick_real
            self._current_time += timedelta(seconds=elapsed * self._speed)
            self._last_tick_real = now
        self._speed = max(0.1, min(value, 60.0))

    def play(self) -> None:
        """Play."""
        if self._state == ClockState.PLAYING:
            return
        self._state = ClockState.PLAYING
        self._last_tick_real = time.monotonic()

    def pause(self) -> None:
        """Pause."""
        if self._state == ClockState.PAUSED:
            return
        if self._last_tick_real is not None:
            now = time.monotonic()
            elapsed = now - self._last_tick_real
            self._current_time += timedelta(seconds=elapsed * self._speed)
        self._state = ClockState.PAUSED
        self._last_tick_real = None

    def tick(self) -> datetime:
        """Tick."""
        if self._state == ClockState.PLAYING and self._last_tick_real is not None:
            now = time.monotonic()
            elapsed = now - self._last_tick_real
            self._last_tick_real = now
            self._current_time += timedelta(seconds=elapsed * self._speed)
        return self._current_time

    def seek_to(self, display_time: datetime) -> None:
        """Seek to."""
        self._current_time = display_time
        if self._state == ClockState.PLAYING:
            self._last_tick_real = time.monotonic()

    def seek_to_offset(self, offset_seconds: float) -> None:
        """Seek to offset."""
        target = self._start_time + timedelta(seconds=offset_seconds)
        self.seek_to(target)
