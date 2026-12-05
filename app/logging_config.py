import logging
import sys
from logging.handlers import RotatingFileHandler

from app import log_levels, settings

LOG_DIR = settings.LOG_HOME
LOG_DIR.mkdir(parents=True, exist_ok=True)

LOG_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
LOG_LEVEL_ENV = "F1UNLEASHED_LOG_LEVEL"
CLIENT_LOG_LEVEL_ENV = "F1UNLEASHED_CLIENT_LOG_LEVEL"
_RAW_LEVEL = settings._instance_override(LOG_LEVEL_ENV)
LOG_LEVEL_NAME, _UNKNOWN_LEVEL = log_levels.parse(_RAW_LEVEL)
LOG_LEVEL = log_levels.LEVELS[LOG_LEVEL_NAME]


def client_log_level() -> str:
    raw = settings._instance_override(CLIENT_LOG_LEVEL_ENV) or _RAW_LEVEL
    return log_levels.parse(raw)[0]


def setup_logging():
    root_logger = logging.getLogger()
    root_logger.setLevel(max(LOG_LEVEL, logging.INFO))

    root_logger.handlers.clear()

    file_handler = RotatingFileHandler(
        LOG_DIR / "app.log",
        maxBytes=10_000_000,
        backupCount=5,
    )
    file_handler.setLevel(LOG_LEVEL)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root_logger.addHandler(file_handler)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(LOG_LEVEL)
    console_handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root_logger.addHandler(console_handler)

    for logger_name in ["uvicorn", "uvicorn.access", "uvicorn.error"]:
        uvicorn_logger = logging.getLogger(logger_name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.addHandler(file_handler)
        uvicorn_logger.addHandler(console_handler)

    logging.getLogger("app").setLevel(LOG_LEVEL if LOG_LEVEL < logging.INFO else logging.NOTSET)
    for logger_name in ["uvicorn", "uvicorn.error", "fastapi", "websockets"]:
        logging.getLogger(logger_name).setLevel(max(LOG_LEVEL, logging.INFO))
    logging.getLogger("uvicorn.access").setLevel(
        logging.INFO if LOG_LEVEL <= log_levels.VERBOSE else logging.WARNING)
    logging.getLogger("aiohttp").setLevel(
        logging.DEBUG if LOG_LEVEL == logging.DEBUG else max(LOG_LEVEL, logging.WARNING))
    logging.getLogger("pdfminer").setLevel(max(LOG_LEVEL, logging.WARNING))

    if _UNKNOWN_LEVEL:
        logging.getLogger(__name__).warning(
            "Unknown %s value %r, using normal", LOG_LEVEL_ENV, _RAW_LEVEL)

    return root_logger
