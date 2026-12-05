"""Parse alerts."""

import logging
import re
import threading
from contextlib import contextmanager
from contextvars import ContextVar

from app import notifications

logger = logging.getLogger(__name__)

_MAX_REASON_CHARS = 500
_context: ContextVar[tuple[str, str]] = ContextVar("pdf_context", default=("unknown", "unknown"))
_sent: set = set()
_lock = threading.Lock()


@contextmanager
def about(event: str, document: str):
    token = _context.set((event, document))
    try:
        yield
    finally:
        _context.reset(token)


def current() -> tuple[str, str]:
    return _context.get()


def _send(key: tuple, message: str) -> None:
    sent = False
    try:
        sent = notifications.send_notification(
            "F1U: PDF parse failure", message, priority="high", tags="warning,formula1")
    except Exception as exc:
        logger.error("Failed to send notification: %s", type(exc).__name__)
    if not sent:
        with _lock:
            _sent.discard(key)


def report(stage: str, reason, *, event: str | None = None, document: str | None = None,
           exc_info: bool = False, log: logging.Logger = logger) -> threading.Thread | None:
    """Report."""
    event = event or _context.get()[0]
    document = document or _context.get()[1]
    text = f"{type(reason).__name__}: {reason}" if isinstance(reason, BaseException) else str(reason)
    log.error("PDF parse failure: event=%s document=%s stage=%s reason=%s",
              event, document, stage, text, exc_info=exc_info)
    key = (event, document, stage, re.sub(r"\d+", "#", text))
    with _lock:
        if key in _sent:
            return None
        _sent.add(key)
    message = f"event: {event}\ndocument: {document}\nstage: {stage}\nreason: {text[:_MAX_REASON_CHARS]}"
    thread = threading.Thread(target=_send, args=(key, message), name="pdf-parse-alert")
    try:
        thread.start()
    except RuntimeError as exc:
        logger.error("Failed to send notification: %s", type(exc).__name__)
        with _lock:
            _sent.discard(key)
        return None
    return thread
