import re

_CIRCUIT_MAP_RE = re.compile(r"circuit\s+map", re.IGNORECASE)
_CIRCUIT_MAP_LABEL_RE = re.compile(r"\s*circuit\s+map\s*", re.IGNORECASE)


def contains_circuit_map(text: str) -> bool:
    return _CIRCUIT_MAP_RE.search(text) is not None


def is_circuit_map_label(text: str) -> bool:
    return _CIRCUIT_MAP_LABEL_RE.fullmatch(text) is not None
