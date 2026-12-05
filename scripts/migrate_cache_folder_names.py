#!/usr/bin/env python3
"""Migrate cache folder names."""
import argparse
import json
import logging
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("migrate_cache_folder_names")

_NEW_SCHEME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_")
_OLD_SCHEME_RE = re.compile(r"^(\d+(?:\.\d+)*)_(.+)$")

DEFAULT_DATA_HOMES = [
    Path("/workspace/data/docker-1950Data"),
    Path("/workspace/data/docker-1988Data"),
]


def _is_new_scheme(dirname: str) -> bool:
    return bool(_NEW_SCHEME_RE.match(dirname))


def _load_json(path: Path) -> dict | None:
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return None


def _registry_entry_for_old_dir(registry: dict | None, year: int, old_name: str) -> str | None:
    """Registry entry for old dir."""
    if registry is None:
        return None
    m = _OLD_SCHEME_RE.match(old_name)
    if not m:
        return None
    round_key, location = m.group(1), m.group(2)
    year_registry = registry.get("years", {}).get(str(year), {})
    for event_name, entry in year_registry.items():
        if entry.get("round_key") == round_key:
            return event_name
    for event_name, entry in year_registry.items():
        from app.services.event_key_service import sanitize_location
        if sanitize_location(entry.get("location", "")) == location:
            return event_name
    return None


def _resolve_new_dirname(
    year: int, old_name: str, registry: dict | None, resolver_data_home: Path,
) -> str | None:
    """Resolve new dirname."""
    from app import settings
    from app.services import calendar_service
    from app.services import event_key_service as eks

    original_data_home = settings.DATA_HOME
    original_cache_dir = calendar_service.CACHE_DIR
    settings.DATA_HOME = resolver_data_home
    calendar_service.CACHE_DIR = resolver_data_home / "cache"
    try:
        m = _OLD_SCHEME_RE.match(old_name)
        if not m:
            return None
        _, location = m.group(1), m.group(2)

        event_name = _registry_entry_for_old_dir(registry, year, old_name)
        if event_name is not None:
            result = eks.resolve_cache_key_for_event(year, event_name)
            if result is not None:
                return result["cache_key"]

        delocated = location.replace("-", " ")
        result = eks.resolve_cache_key_for_location(year, delocated)
        if result is not None:
            return result["cache_key"]
        return None
    finally:
        settings.DATA_HOME = original_data_home
        calendar_service.CACHE_DIR = original_cache_dir


def migrate_data_home(data_home: Path, reference_data_home: Path | None = None) -> list[tuple[Path, Path]]:
    """Migrate data home."""
    renames: list[tuple[Path, Path]] = []
    cache_dir = data_home / "cache"
    if not cache_dir.is_dir():
        logger.info("%s: no cache/ directory, nothing to migrate", data_home)
        return renames

    has_own_calendar = any((cache_dir / d.name / "schedule.json").exists()
                            for d in cache_dir.iterdir() if d.is_dir() and d.name.isdigit())
    resolver_home = data_home if has_own_calendar else (reference_data_home or data_home)
    if not has_own_calendar:
        logger.warning(
            "%s has no cache/<year>/schedule.json of its own -- using %s as "
            "a read-only calendar reference to resolve Grand Prix dates",
            data_home, resolver_home)

    registry = _load_json(data_home / "event_key_registry.json")

    for year_dir in sorted(cache_dir.iterdir()):
        if not year_dir.is_dir() or not year_dir.name.isdigit():
            continue
        year = int(year_dir.name)

        for event_dir in sorted(year_dir.iterdir()):
            if not event_dir.is_dir():
                continue
            old_name = event_dir.name

            if _is_new_scheme(old_name):
                logger.info("%s: already in new scheme, skipping", event_dir)
                continue

            if not _OLD_SCHEME_RE.match(old_name):
                logger.info(
                    "%s: does not match the old <ordinal>_<location> scheme, "
                    "skipping (not a migration target)", event_dir)
                continue

            new_name = _resolve_new_dirname(year, old_name, registry, resolver_home)
            if new_name is None:
                logger.warning(
                    "%s: could not resolve a new-scheme name (no calendar "
                    "match by registry or location) -- leaving unchanged",
                    event_dir)
                continue

            new_path = event_dir.parent / new_name
            if new_path.exists():
                logger.warning(
                    "%s: target %s already exists -- skipping to avoid "
                    "clobbering", event_dir, new_path)
                continue

            event_dir.rename(new_path)
            logger.info("RENAMED %s -> %s", event_dir, new_path)
            renames.append((event_dir, new_path))

    return renames


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "data_homes", nargs="*", type=Path,
        help="Data home(s) to migrate. Defaults to the two known real data "
             "homes if omitted.")
    parser.add_argument(
        "--reference-data-home", type=Path, default=DEFAULT_DATA_HOMES[0],
        help="Data home to use as a read-only calendar reference for data "
             "homes with no calendar_store.json of their own (default: %(default)s)")
    args = parser.parse_args()

    data_homes = args.data_homes or DEFAULT_DATA_HOMES

    total_renames = []
    for data_home in data_homes:
        if not data_home.is_dir():
            logger.warning("%s does not exist, skipping", data_home)
            continue
        logger.info("=== Migrating %s ===", data_home)
        renames = migrate_data_home(data_home, reference_data_home=args.reference_data_home)
        total_renames.extend(renames)
        logger.info("=== %s: %d directory(ies) renamed ===", data_home, len(renames))

    logger.info("Migration complete: %d directory(ies) renamed in total", len(total_renames))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
