"""Analysis."""

from importlib.util import find_spec

from app import settings


def runs_here() -> bool:
    return not settings.fed_by_ds() and find_spec(f"{__name__}.pecking_order") is not None
