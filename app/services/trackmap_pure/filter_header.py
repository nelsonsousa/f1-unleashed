"""Filter header."""

from __future__ import annotations

import re

from app.services.circuit_map_match import is_circuit_map_label

_TITLE_SEPARATOR = re.compile(r"-(?=\s)|(?<=\s)-")

CIRCUIT_MAP_LABEL = "Circuit Map"
HEADER_Y_TOLERANCE = 1.0


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _title_bands(strings: list[dict]) -> list[list[dict]]:
    bands: list[tuple[float, float, list[dict]]] = []
    for obj in sorted(strings, key=lambda o: o["bbox"][1], reverse=True):
        centre = (obj["bbox"][1] + obj["bbox"][3]) / 2
        for index, (low, high, members) in enumerate(bands):
            if low <= centre <= high:
                members.append(obj)
                bands[index] = (min(low, obj["bbox"][1]), max(high, obj["bbox"][3]), members)
                break
        else:
            bands.append((obj["bbox"][1], obj["bbox"][3], [obj]))
    return [members for _, _, members in bands]


def _band_text(band: list[dict]) -> str:
    return "".join(obj["text"] for obj in sorted(band, key=lambda obj: obj["bbox"][0]))


def _split_title(band_texts: list[str]) -> tuple[str, str]:
    for text in band_texts:
        match = _TITLE_SEPARATOR.search(text)
        if match:
            return text[: match.start()].strip(), text[match.end():].strip()
    raise ValueError(f"filterHeader: no name/location separator in title {band_texts!r}")


def filter_header(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    strings = [obj for obj in elements if _is_string_object(obj) and obj["text"].strip()]
    circuit_map_strings = [obj for obj in strings if is_circuit_map_label(obj["text"])]
    if not circuit_map_strings:
        raise ValueError(f"filterHeader: no string containing {CIRCUIT_MAP_LABEL!r} found")

    cm_y0 = max(obj["bbox"][1] for obj in circuit_map_strings)
    threshold_y0 = cm_y0 - HEADER_Y_TOLERANCE

    above = [obj for obj in strings
             if obj["bbox"][1] > cm_y0 and not is_circuit_map_label(obj["text"])]
    event_official_name, track_location = _split_title(
        [_band_text(band) for band in _title_bands(above)])

    removed_ids = {id(obj) for obj in elements if obj["bbox"][3] >= threshold_y0}
    remaining_elements = [obj for obj in elements if id(obj) not in removed_ids]

    new_track_object = {
        **track_object,
        "eventOfficialName": event_official_name,
        "trackLocation": track_location,
    }

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
