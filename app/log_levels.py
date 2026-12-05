"""Log levels."""

import logging

from app.log_default import DEFAULT_LEVEL

VERBOSE = 15
logging.addLevelName(VERBOSE, "VERBOSE")

LEVELS = {"error": logging.ERROR, "warning": logging.WARNING, "normal": logging.INFO, "verbose": VERBOSE, "debug": logging.DEBUG}


def parse(raw: str | None) -> tuple[str, bool]:
    """Parse."""
    name = (raw or "").strip().lower()
    if not name:
        return DEFAULT_LEVEL, False
    if name in LEVELS:
        return name, False
    return "normal", True
