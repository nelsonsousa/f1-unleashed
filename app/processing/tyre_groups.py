from typing import Optional

DRY = "DRY"
INTER = "INTER"
WET = "WET"
GROUPS = (DRY, INTER, WET)

_GROUP = {
    "SOFT": DRY,
    "MEDIUM": DRY,
    "HARD": DRY,
    "INTERMEDIATE": INTER,
    "WET": WET,
}

REFERENCE_ORDER = {
    DRY: (DRY,),
    INTER: (INTER, WET),
    WET: (WET, INTER),
}


def tyre_group(compound) -> Optional[str]:
    if not isinstance(compound, str):
        return None
    return _GROUP.get(compound.strip().upper())
