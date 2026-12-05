"""Filter footer."""

from __future__ import annotations

FOOTER_MARGIN = 1.0
_COPYRIGHT_MARKERS = ("©", "Copyright", "(C)")


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _is_copyright_string(obj: dict) -> bool:
    lowered_text = obj["text"].lower()
    return any(marker.lower() in lowered_text for marker in _COPYRIGHT_MARKERS)


def filter_footer(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    strings = [obj for obj in elements if _is_string_object(obj)]
    strings_bottom_up = sorted(strings, key=lambda obj: obj["bbox"][1])

    copyright_string = next(
        (obj for obj in strings_bottom_up if _is_copyright_string(obj)), None
    )
    if copyright_string is None:
        return {"trackObject": {**track_object}, "elementsObject": list(elements)}

    threshold = copyright_string["bbox"][3] + FOOTER_MARGIN

    removed_ids = {id(obj) for obj in elements if obj["bbox"][3] <= threshold}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    new_track_object = {**track_object}

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
