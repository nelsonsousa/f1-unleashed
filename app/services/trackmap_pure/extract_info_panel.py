"""Extract info panel."""

from __future__ import annotations

import logging
import re

from app import parse_alerts

logger = logging.getLogger(__name__)

_VALUE_SEPARATOR = re.compile(r"-(?=\s)|(?<=\s)-")
_ZONE_LABEL = re.compile(r"zone\s*a\s*(\d+)", re.IGNORECASE)
_LENGTH_VALUE = re.compile(r"^([\d.]+)\s*(km|m)$", re.IGNORECASE)

HEADER_Y_TOLERANCE = 1.0
ROW_Y_TOLERANCE = 1.2
CONTINUATION_X_TOLERANCE = 3.0
MAX_CONTINUATION_LINES = 3

_SECTOR_LABELS = ("sector 1", "sector 2", "sector 3")
_INTERMEDIATE_PREFIXES = {"S1": "intermediate 1", "S2": "intermediate 2"}
_SPEED_TRAP_PREFIX = "speed trap"
_CENTRELINE_LABEL = re.compile(r"^circuit\s*centre?line\s*length\b", re.IGNORECASE)


def _is_string_object(obj: dict) -> bool:
    return "text" in obj


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).lower()


def _group_rows(strings: list[dict]) -> list[list[dict]]:
    ordered = sorted(strings, key=lambda obj: obj["bbox"][1])
    groups: list[list[dict]] = []
    for obj in ordered:
        if groups and obj["bbox"][1] - groups[-1][-1]["bbox"][1] <= ROW_Y_TOLERANCE:
            groups[-1].append(obj)
        else:
            groups.append([obj])
    groups.sort(key=lambda group: max(m["bbox"][1] for m in group), reverse=True)
    return groups


def _find_unique(strings: list[dict], predicate, description: str) -> dict:
    matches = [s for s in strings if predicate(_norm(s["text"]))]
    if len(matches) != 1:
        raise ValueError(
            f"extractInfoPanel: expected exactly 1 match for {description}, "
            f"found {len(matches)}"
        )
    return matches[0]


def _strip_value_prefix(text: str) -> str:
    match = _VALUE_SEPARATOR.search(text)
    return text[match.end():].strip() if match else text.strip()


def _extract_labelled_value(label_obj: dict, row_group: list[dict], consumed_ids: set[int]):
    inline_match = _VALUE_SEPARATOR.search(label_obj["text"])
    if inline_match:
        return label_obj["text"][inline_match.end():].strip(), None

    candidates = sorted(
        (o for o in row_group
         if id(o) not in consumed_ids and o is not label_obj
         and o["bbox"][0] > label_obj["bbox"][0]),
        key=lambda o: o["bbox"][0],
    )
    if not candidates:
        raise ValueError(
            f"extractInfoPanel: no value object found for label {label_obj['text']!r}"
        )
    value_obj = candidates[0]
    return _strip_value_prefix(value_obj["text"]), value_obj


def _parse_length_metres(raw_value: str, label: str) -> float | int:
    stripped = raw_value.strip()
    match = _LENGTH_VALUE.match(stripped)
    if not match:
        raise ValueError(
            f"extractInfoPanel: could not parse a length from {label} value {raw_value!r}"
        )
    number = float(match.group(1))
    unit = match.group(2).lower()
    metres = number * 1000 if unit == "km" else number
    return int(metres) if metres == int(metres) else metres


def _append_continuations(
    value_text: str,
    value_obj: dict | None,
    row_groups: list[list[dict]],
    row_index_by_id: dict[int, int],
    consumed_ids: set[int],
) -> str:
    if value_obj is None:
        return value_text

    row_idx = row_index_by_id[id(value_obj)]
    anchor_x0 = value_obj["bbox"][0]
    text = value_text
    for offset in range(1, MAX_CONTINUATION_LINES + 1):
        next_idx = row_idx + offset
        if next_idx >= len(row_groups):
            break
        candidates = [
            o for o in row_groups[next_idx]
            if id(o) not in consumed_ids and abs(o["bbox"][0] - anchor_x0) <= CONTINUATION_X_TOLERANCE
        ]
        if not candidates:
            break
        if len(candidates) > 1:
            raise ValueError(
                f"extractInfoPanel: ambiguous continuation candidates for value {value_text!r}"
            )
        continuation = candidates[0]
        text = f"{text} {continuation['text'].strip()}".strip()
        consumed_ids.add(id(continuation))
    return text


_COLOUR_TOLERANCE = 0.01


def _colours_match(a, b) -> bool:
    if not isinstance(a, (tuple, list)) or not isinstance(b, (tuple, list)) or len(a) != len(b):
        return False
    return all(abs(x - y) <= _COLOUR_TOLERANCE for x, y in zip(a, b))


def _is_plain_black(colour) -> bool:
    if isinstance(colour, (int, float)):
        return abs(colour) <= _COLOUR_TOLERANCE
    if isinstance(colour, (tuple, list)) and len(colour) == 3:
        return all(abs(component) <= _COLOUR_TOLERANCE for component in colour)
    return False


def _validate_grip_colour(obj: dict, normal_colour, low_colour, is_left: bool, zone_number: int) -> None:
    expected_colour = normal_colour if is_left else low_colour
    colour = obj.get("color")
    if _colours_match(colour, expected_colour):
        return
    if _is_plain_black(colour) and obj["text"].strip().lower() == "n/a":
        return
    side_name = "normal-grip" if is_left else "low-grip"
    raise ValueError(
        f"extractInfoPanel: zone A{zone_number} value {obj['text']!r} sits in the "
        f"{side_name} column (by position) but has colour {colour!r}, which matches "
        f"neither this side's reference colour {expected_colour!r} nor plain black on "
        f"a genuine 'n/a' cell"
    )


def _extract_zones(
    zone_label_objs: list[dict],
    row_groups: list[list[dict]],
    row_index_by_id: dict[int, int],
    consumed_ids: set[int],
    normal_colour,
    low_colour,
) -> tuple[list[dict], list[dict]]:
    zones_by_number: dict[int, dict] = {}
    for label_obj in zone_label_objs:
        match = _ZONE_LABEL.search(label_obj["text"])
        if not match:
            raise ValueError(
                f"extractInfoPanel: zone label {label_obj['text']!r} did not match the "
                "expected 'ZONE A<N>' pattern"
            )
        zone_number = int(match.group(1))
        row_group = row_groups[row_index_by_id[id(label_obj)]]
        label_x0 = label_obj["bbox"][0]

        left = [o for o in row_group if id(o) not in consumed_ids and o["bbox"][0] < label_x0]
        right = [o for o in row_group if id(o) not in consumed_ids and o["bbox"][0] > label_x0]
        if len(left) != 1:
            raise ValueError(
                f"extractInfoPanel: zone A{zone_number} expected exactly 1 candidate "
                f"value left of the zone label, found {len(left)}"
            )
        if len(right) != 1:
            raise ValueError(
                f"extractInfoPanel: zone A{zone_number} expected exactly 1 candidate "
                f"value right of the zone label, found {len(right)}"
            )
        left_obj, right_obj = left[0], right[0]
        _validate_grip_colour(left_obj, normal_colour, low_colour, True, zone_number)
        _validate_grip_colour(right_obj, normal_colour, low_colour, False, zone_number)
        normal_obj, low_obj = left_obj, right_obj
        consumed_ids.update({id(label_obj), id(normal_obj), id(low_obj)})

        zones_by_number[zone_number] = {
            "number": zone_number,
            "normal_text": normal_obj["text"].strip(),
            "low_text": low_obj["text"].strip(),
        }

    if not zones_by_number:
        return [], []

    max_zone = max(zones_by_number)
    expected = set(range(1, max_zone + 1))
    if set(zones_by_number) != expected:
        raise ValueError(
            f"extractInfoPanel: straight-mode zone numbers are not contiguous 1..N, "
            f"found {sorted(zones_by_number)}"
        )

    normal_grip = []
    low_grip = []
    for number in range(1, max_zone + 1):
        zone = zones_by_number[number]
        zone_str = str(number)
        normal_grip.append(
            {} if zone["normal_text"].lower() == "n/a"
            else {"zone": zone_str, "location": zone["normal_text"]}
        )
        low_grip.append(
            {} if zone["low_text"].lower() == "n/a"
            else {"zone": zone_str, "location": zone["low_text"]}
        )
    return normal_grip, low_grip


def _consume_zero_zone_marker(
    panel_strings: list[dict],
    consumed_ids: set[int],
    straight_mode_x0: float,
) -> None:
    candidates = [
        o for o in panel_strings
        if id(o) not in consumed_ids
        and o["text"].strip().lower() == "n/a"
        and o["bbox"][0] >= straight_mode_x0
    ]
    if len(candidates) > 1:
        raise ValueError(
            "extractInfoPanel: found more than one unclaimed 'N/A' string under the "
            "Straight Mode column on a zero-zone track -- expected at most one"
        )
    if candidates:
        consumed_ids.add(id(candidates[0]))


def extract_info_panel(state: dict) -> dict:
    track_object = state["trackObject"]
    elements = state["elementsObject"]

    legend = track_object.get("legend")
    if not legend or "straightMode" not in legend:
        raise ValueError(
            "extractInfoPanel: trackObject has no legend.straightMode -- extract_legend "
            "must run before extract_info_panel in the pipeline"
        )
    normal_colour = legend["straightMode"]["normalGrip"]["colour"]
    low_colour = legend["straightMode"]["lowGrip"]["colour"]
    if normal_colour is None or low_colour is None:
        raise ValueError(
            "extractInfoPanel: legend.straightMode normalGrip/lowGrip colour is missing"
        )

    strings = [obj for obj in elements if _is_string_object(obj)]

    circuit_data_hdr = _find_unique(strings, lambda t: t == "circuit data", "'Circuit Data' header")
    header_y = circuit_data_hdr["bbox"][1]

    header_row_strings = [s for s in strings if abs(s["bbox"][1] - header_y) <= HEADER_Y_TOLERANCE]

    overtake_hdr = _find_unique(
        header_row_strings,
        lambda t: t == "overtake",
        "'Overtake' header on the Circuit Data header row",
    )
    straight_hdr = _find_unique(
        header_row_strings,
        lambda t: t == "straight mode",
        "'Straight Mode' header on the Circuit Data header row",
    )

    consumed_ids: set[int] = {id(circuit_data_hdr), id(overtake_hdr), id(straight_hdr)}

    panel_strings = [
        s for s in strings
        if s["bbox"][1] <= header_y + HEADER_Y_TOLERANCE and id(s) not in consumed_ids
    ]
    row_groups = _group_rows(panel_strings)
    row_index_by_id = {id(o): idx for idx, group in enumerate(row_groups) for o in group}

    def row_of(obj: dict) -> list[dict]:
        return row_groups[row_index_by_id[id(obj)]]

    sector_length: dict[str, dict] = {}
    sector_names = {"sector 1": ("S1", "Sector 1"), "sector 2": ("S2", "Sector 2"), "sector 3": ("S3", "Sector 3")}
    for label_text in _SECTOR_LABELS:
        label_obj = _find_unique(panel_strings, lambda t, lt=label_text: t == lt, f"{label_text!r} label")
        consumed_ids.add(id(label_obj))
        value_text, value_obj = _extract_labelled_value(label_obj, row_of(label_obj), consumed_ids)
        if value_obj is not None:
            consumed_ids.add(id(value_obj))
        key, name = sector_names[label_text]
        sector_length[key] = {"name": name, "length": _parse_length_metres(value_text, label_text)}

    centreline_label = _find_unique(
        panel_strings, lambda t: bool(_CENTRELINE_LABEL.match(t)), "'Circuit Centreline Length' label"
    )
    consumed_ids.add(id(centreline_label))
    centreline_value_text, centreline_value_obj = _extract_labelled_value(
        centreline_label, row_of(centreline_label), consumed_ids
    )
    if centreline_value_obj is not None:
        consumed_ids.add(id(centreline_value_obj))
    track_length = _parse_length_metres(centreline_value_text, "'Circuit Centreline Length'")

    track_markers: dict[str, dict] = {}
    marker_value_objs: dict[str, dict | None] = {}
    marker_value_texts: dict[str, str] = {}
    for key, prefix in _INTERMEDIATE_PREFIXES.items():
        label_obj = _find_unique(
            panel_strings, lambda t, p=prefix: t.startswith(p), f"'Intermediate' label ({key})"
        )
        consumed_ids.add(id(label_obj))
        value_text, value_obj = _extract_labelled_value(label_obj, row_of(label_obj), consumed_ids)
        if value_obj is not None:
            consumed_ids.add(id(value_obj))
        marker_value_texts[key] = value_text
        marker_value_objs[key] = value_obj

    speed_trap_label = _find_unique(
        panel_strings, lambda t: t.startswith(_SPEED_TRAP_PREFIX), "'Speed Trap' label"
    )
    consumed_ids.add(id(speed_trap_label))
    speed_trap_value_text, speed_trap_value_obj = _extract_labelled_value(
        speed_trap_label, row_of(speed_trap_label), consumed_ids
    )
    if speed_trap_value_obj is not None:
        consumed_ids.add(id(speed_trap_value_obj))
    marker_value_texts["T"] = speed_trap_value_text
    marker_value_objs["T"] = speed_trap_value_obj

    detection_label = _find_unique(panel_strings, lambda t: t == "detection", "'Detection' label")
    consumed_ids.add(id(detection_label))
    detection_value_text, detection_value_obj = _extract_labelled_value(
        detection_label, row_of(detection_label), consumed_ids
    )
    if detection_value_obj is not None:
        consumed_ids.add(id(detection_value_obj))

    activation_label = _find_unique(panel_strings, lambda t: t == "activation", "'Activation' label")
    consumed_ids.add(id(activation_label))
    activation_value_text, activation_value_obj = _extract_labelled_value(
        activation_label, row_of(activation_label), consumed_ids
    )
    if activation_value_obj is not None:
        consumed_ids.add(id(activation_value_obj))

    for key, value_obj in marker_value_objs.items():
        marker_value_texts[key] = _append_continuations(
            marker_value_texts[key], value_obj, row_groups, row_index_by_id, consumed_ids
        )
    detection_value_text = _append_continuations(
        detection_value_text, detection_value_obj, row_groups, row_index_by_id, consumed_ids
    )
    activation_value_text = _append_continuations(
        activation_value_text, activation_value_obj, row_groups, row_index_by_id, consumed_ids
    )

    for key in ("S1", "S2", "T"):
        track_markers[key] = {"location": marker_value_texts[key]}

    zone_label_objs = [
        s for s in panel_strings
        if id(s) not in consumed_ids and _ZONE_LABEL.search(s["text"])
    ]
    try:
        normal_grip, low_grip = _extract_zones(
            zone_label_objs, row_groups, row_index_by_id, consumed_ids, normal_colour, low_colour
        )
        if not normal_grip and not low_grip:
            _consume_zero_zone_marker(panel_strings, consumed_ids, straight_hdr["bbox"][0])
    except ValueError as exc:
        parse_alerts.report("extract_info_panel", f"straight-mode zone text boxes skipped: {exc}",
                            log=logger)
        normal_grip, low_grip = [], []

    new_track_object = {
        **track_object,
        "trackData": {
            "trackLength": track_length,
            "sectorLength": sector_length,
            "trackMarkers": track_markers,
            "overtakeMode": {
                "detection": {"location": detection_value_text},
                "activation": {"location": activation_value_text},
            },
            "straightMode": {
                "normalGrip": normal_grip,
                "lowGrip": low_grip,
            },
        },
    }

    remaining_elements = [obj for obj in elements if id(obj) not in consumed_ids]

    return {"trackObject": new_track_object, "elementsObject": remaining_elements}
