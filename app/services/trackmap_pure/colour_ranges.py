"""Colour ranges."""

from __future__ import annotations

COLOUR_RANGE_TOLERANCE = 0.0

CORNER_LABEL_COLOUR_RANGE = {"r": (0.0, 0.25), "g": (0.0, 0.25), "b": (0.75, 1.0)}
STRAIGHT_MODE_LOW_GRIP_COLOUR_RANGE = {"r": (0.0, 0.25), "g": (0.25, 0.75), "b": (0.75, 1.0)}
MARSHAL_POST_COLOUR_RANGE = {"r": (0.75, 1.0), "g": (0.25, 0.75), "b": (0.0, 0.25)}
PANEL_RED_COLOUR_RANGE = {"r": (0.75, 1.0), "g": (0.0, 0.25), "b": (0.0, 0.25)}
PANEL_YELLOW_COLOUR_RANGE = {"r": (0.75, 1.0), "g": (0.75, 1.0), "b": (0.0, 0.5)}


def colour_in_range(colour: object, colour_range: dict,
                    tolerance: float = COLOUR_RANGE_TOLERANCE) -> bool:
    if not isinstance(colour, (tuple, list)) or len(colour) != 3:
        return False
    return all(
        lo - tolerance <= value <= hi + tolerance
        for value, (lo, hi) in zip(colour, (colour_range["r"], colour_range["g"], colour_range["b"]))
    )
