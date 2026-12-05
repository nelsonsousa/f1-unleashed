"""Base."""

from abc import ABC, abstractmethod

from app.processing.message_bus import SessionMessageBus


class Processor(ABC):
    """Processor."""

    def __init__(self, bus: SessionMessageBus, session_type: str):
        self._bus = bus
        self._session_type = session_type
        self._skip_animations = False

    @property
    def skip_animations(self) -> bool:
        """Skip animations."""
        return self._skip_animations

    @skip_animations.setter
    def skip_animations(self, value: bool) -> None:
        self._skip_animations = value

    @abstractmethod
    def subscribe(self) -> None:
        """Subscribe."""

    @property
    def pending_work(self) -> bool:
        return False

    async def wait_pending(self) -> None:
        return None

    def close(self) -> None:
        return None

    def on_session_end(self, last_ts) -> None:
        return None

    def session_meta(self) -> dict:
        return {}
