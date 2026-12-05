import importlib
import inspect
import json
import logging
import pkgutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from app.processing import processors as default_package
from app.processing.processors.base import Processor

logger = logging.getLogger(__name__)

DEFAULT_CONFIG = Path(__file__).with_name("processor_priorities.json")


@dataclass
class ProcessorContext:
    bus: Any
    session_type: str
    session_path: Path
    year: Optional[int] = None

    def arguments(self) -> dict:
        return {
            "bus": self.bus,
            "session_type": self.session_type,
            "session_path": Path(self.session_path),
            "event_dir": Path(self.session_path).parent,
            "year": self.year,
        }


def load_priorities(config_path: Path = DEFAULT_CONFIG) -> tuple[dict, Optional[float]]:
    try:
        raw = json.loads(Path(config_path).read_text())
    except (OSError, ValueError):
        logger.error("processor priorities unreadable: %s", config_path, exc_info=True)
        return {}, None
    priorities = {k: v for k, v in raw.get("priorities", {}).items() if isinstance(v, (int, float))}
    default = raw.get("default_priority")
    return priorities, default if isinstance(default, (int, float)) else None


def discover(package=default_package, resolve: bool = True) -> list[type]:
    found: list[type] = []
    for info in pkgutil.iter_modules(package.__path__):
        if info.name == "base" or info.name.startswith("_"):
            continue
        name = f"{package.__name__}.{info.name}"
        try:
            module = importlib.import_module(name)
        except Exception:
            logger.error("processor module %s failed to import, skipped", name, exc_info=True)
            continue
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if (cls.__module__ == name and issubclass(cls, Processor)
                    and not inspect.isabstract(cls) and vars(cls).get("loadable", True)):
                found.append(cls)
    if resolve:
        replaced = {name for cls in found for name in getattr(cls, "supersedes", ())}
        found = [cls for cls in found if cls.__name__ not in replaced]
    return found


def build(cls: type, context: ProcessorContext) -> Optional[Processor]:
    available = context.arguments()
    kwargs = {}
    for param in list(inspect.signature(cls.__init__).parameters.values())[1:]:
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.name in available:
            kwargs[param.name] = available[param.name]
        elif param.default is param.empty:
            logger.error("processor %s needs %r, which the context does not provide, skipped",
                         cls.__name__, param.name)
            return None
    try:
        return cls(**kwargs)
    except Exception:
        logger.error("processor %s failed to build, skipped", cls.__name__, exc_info=True)
        return None


def load_processors(context: ProcessorContext, package=default_package,
                    config_path: Path = DEFAULT_CONFIG) -> list[Processor]:
    priorities, default = load_priorities(config_path)
    unlisted = default if default is not None else float("inf")
    built = []
    failed = []
    for cls in discover(package):
        proc = build(cls, context)
        if proc is None:
            failed.append(cls.__name__)
        else:
            built.append((priorities.get(cls.__name__, unlisted), cls.__name__, proc))
    built.sort(key=lambda t: (t[0], t[1]))
    logger.info("processors loaded (%d): %s; not loaded: %s", len(built),
                ", ".join(n for _, n, _ in built),
                ", ".join(sorted(failed)) or "none")
    return [proc for _, _, proc in built]
