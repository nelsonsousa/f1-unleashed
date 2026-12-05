"""Trackmap legend fallback unit."""
import importlib
import pkgutil
import re
from unittest import mock

import pytest

from tests import _trackmap_brazil_support as sup
from tests.regression.test_1017_track_map_drop_validations import _write

BLUE = (0.0, 0.246, 1.0)
PURE_PKG = "app.services.trackmap_pure"



def _pdf_with_strings(tmp_path, extra_ops):
    ops = [("F1", 11.16, 20, 718.1, "FORMULA 1 UNITED STATES GRAND PRIX 2026 - Austin"),
           ("F1", 11.16, 20, 690, "Circuit Map"),
           ("F1", 8, 20, 400, "LEGEND")] + extra_ops
    return _write(tmp_path, ops)


def _first_stage_input(pdf):
    from app.services.trackmap_pure import build_track_map as b

    seen = {}

    def recorder(state):
        seen["state"] = state
        return state

    recorder.__name__ = "recorder"
    with mock.patch.object(b, "STAGES", (recorder,)):
        b.run_stages(str(pdf))
    return seen["state"]


def _zone_strings(state):
    return [(o["text"], tuple(o["bbox"])) for o in state["elementsObject"]
            if "text" in o and o["text"].strip() == "ZONE A1"]


def test_ac2_identical_strings_are_collapsed_before_first_stage(tmp_path):
    pdf = _pdf_with_strings(tmp_path, [("F1", 8, 100, 300, "ZONE A1"), ("F1", 8, 100, 300, "ZONE A1")])
    assert len(_zone_strings(_first_stage_input(pdf))) == 1


def test_ac2_triplicate_strings_collapse_to_one(tmp_path):
    pdf = _pdf_with_strings(tmp_path, [("F1", 8, 100, 300, "ZONE A1")] * 3)
    assert len(_zone_strings(_first_stage_input(pdf))) == 1


def test_ac2_same_text_different_coordinates_both_survive(tmp_path):
    pdf = _pdf_with_strings(tmp_path, [("F1", 8, 100, 300, "ZONE A1"), ("F1", 8, 200, 300, "ZONE A1")])
    assert len(_zone_strings(_first_stage_input(pdf))) == 2


def test_ac2_same_coordinates_different_size_both_survive(tmp_path):
    pdf = _pdf_with_strings(tmp_path, [("F1", 8, 100, 300, "ZONE A1"), ("F1", 9, 100, 300, "ZONE A1")])
    assert len(_zone_strings(_first_stage_input(pdf))) == 2


def test_ac2_different_text_same_coordinates_both_survive(tmp_path):
    pdf = _pdf_with_strings(tmp_path, [("F1", 8, 100, 300, "ZONE A1"), ("F1", 8, 100, 300, "ZONE A2")])
    texts = [o["text"].strip() for o in _first_stage_input(pdf)["elementsObject"] if "text" in o]
    assert "ZONE A1" in texts and "ZONE A2" in texts



def _strip_row(state, label_text, *, strings=True, curves=True):
    elements = state["elementsObject"]
    label = next(o for o in elements if "text" in o and o["text"].strip().lower() == label_text)
    cy = (label["bbox"][1] + label["bbox"][3]) / 2
    half = (label["bbox"][3] - label["bbox"][1]) / 2 + 1.0

    def in_row(o):
        if o is label:
            return False
        c = (o["bbox"][1] + o["bbox"][3]) / 2
        near = abs(c - cy) <= half and abs(o["bbox"][0] - label["bbox"][0]) < 120 \
            and (o["bbox"][2] - o["bbox"][0]) < 60
        if "text" in o:
            return strings and near
        return curves and near

    removed = [o for o in elements if in_row(o)]
    state["elementsObject"] = [o for o in elements if not any(o is r for r in removed)]
    return removed


def test_ac3_ac6b_blank_fia_row_on_reference_legend_gives_default_not_label_colour():
    from app.services.trackmap_pure.extract_legend import extract_legend

    state = sup.state_before_legend(sup.australia_pdf())
    removed = _strip_row(state, "fia light panel")
    assert any("text" not in o for o in removed) and any("text" in o for o in removed)
    legend = extract_legend(state)["trackObject"]["legend"]
    assert tuple(legend["marshallPanelIcon"]["colour"]) == (1, 0, 0)
    assert tuple(legend["marshallPanelLabel"]["colour"]) == (1, 0, 0)
    label = next(o for o in state["elementsObject"]
                 if "text" in o and o["text"].strip().lower() == "fia light panel")
    assert label["color"] != (1, 0, 0)


@pytest.mark.parametrize("row, expect", [("start line", "start line"), ("control line", "control line")])
def test_ac7_missing_start_or_control_icon_still_raises_naming_the_item(row, expect):
    from app.services.trackmap_pure.extract_legend import extract_legend

    state = sup.state_before_legend(sup.brazil_pdf())
    removed = _strip_row(state, row, strings=False)
    assert removed
    with pytest.raises(ValueError, match=expect):
        extract_legend(state)


def test_ac7_missing_start_icon_raises_even_when_fia_row_is_blank():
    from app.services.trackmap_pure.extract_legend import extract_legend

    state = sup.state_before_legend(sup.australia_pdf())
    _strip_row(state, "fia light panel")
    _strip_row(state, "start line", strings=False)
    with pytest.raises(ValueError, match="start line"):
        extract_legend(state)



def _corner_state(strings, legend_corner=None, legend_post=(1.0, 0.496, 0.0), omit_corner_key=False):
    legend = {"marshallPost": {"colour": legend_post}}
    if not omit_corner_key:
        legend["cornerLabel"] = {"colour": legend_corner}
    return {"trackObject": {"legend": legend, "centerline": sup.circle_centerline()},
            "elementsObject": strings}


def _labels(texts, colour, y0=0.0):
    return [sup.string(t, (300 + 100 * __import__("math").cos(i), 400 + i * 3 + y0, 310, 410 + i * 3 + y0), colour)
            for i, t in enumerate(texts)]


def _run_corners(strings, **kw):
    from app.services.trackmap_pure.extract_corner_labels import extract_corner_labels

    out = extract_corner_labels(_corner_state(strings, **kw))
    return sorted(c["text"] for c in out["trackObject"]["cornerLabels"])


DECOY = (0.0, 0.8, 0.0)
POSTS = _labels(["M1", "M2"], (1.0, 0.496, 0.0), 50)


@pytest.mark.parametrize("legend_colour", [None, 0.0, (0.0, 0.0, 0.0), "ABSENT"])
@pytest.mark.parametrize("map_colour", [(0.0, 0.0, 1.0), BLUE])
def test_ac6a_untrusted_legend_corner_colour_falls_back_to_blue_default(legend_colour, map_colour):
    corners = _labels(["1", "2", "3"], map_colour)
    decoy = _labels(["7", "8", "9", "10", "11"], DECOY, 100)
    kw = {"omit_corner_key": True} if legend_colour == "ABSENT" else {"legend_corner": legend_colour}
    assert _run_corners(corners + decoy + POSTS, **kw) == ["1", "2", "3"]


def test_ac6a_default_blue_rejects_low_grip_blue():
    corners = _labels(["1", "2", "3"], (0.0, 0.0, 1.0))
    low_grip = _labels(["4", "5", "6", "7", "8"], (0.0, 0.496, 1.0), 100)
    assert _run_corners(corners + low_grip + POSTS, legend_corner=0.0) == ["1", "2", "3"]


def test_ac6c_usable_legend_corner_colour_is_used_not_the_default():
    green = _labels(["1", "2", "3"], DECOY)
    blue = _labels(["7", "8", "9", "10", "11"], (0.0, 0.0, 1.0), 100)
    assert _run_corners(green + blue + POSTS, legend_corner=DECOY) == ["1", "2", "3"]


@pytest.mark.parametrize("colour, accepted", [
    ((0.0, 0.0, 1.0), True), ((0.0, 0.246, 1.0), True),
    ((0.25, 0.25, 0.75), True), ((0.0, 0.25, 1.0), True),
    ((0.26, 0.0, 1.0), False), ((0.0, 0.26, 1.0), False), ((0.0, 0.0, 0.74), False),
    ((0.0, 0.496, 1.0), False),
])
def test_ac9_corner_default_range_boundaries(colour, accepted):
    candidate = _labels(["1", "2", "3"], colour)
    decoy = _labels(["7", "8", "9", "10", "11"], DECOY, 100)
    try:
        got = _run_corners(candidate + decoy + POSTS, legend_corner=0.0)
    except ValueError:
        got = []
    assert (got == ["1", "2", "3"]) is accepted


@pytest.mark.parametrize("post_colour", [(1.0, 0.0, 0.0), (1.0, 0.246, 0.0), (1.0, 0.496, 0.0)])
@pytest.mark.parametrize("text", ["M5", "M6.1", "M1.0a", "M10A", "M0.4", "M12B"])
def test_ac8_marshal_posts_never_become_corner_labels_whatever_their_rgb(post_colour, text):
    corners = _labels(["1", "2", "3"], BLUE)
    posts = _labels([text, "M7"], post_colour, 50)
    assert _run_corners(corners + posts, legend_corner=BLUE) == ["1", "2", "3"]


def test_ac8_posts_in_two_colours_on_one_page_are_all_discarded():
    corners = _labels(["1", "2", "3"], BLUE)
    orange = _labels(["M1", "M2"], (1.0, 0.496, 0.0), 50)
    red = _labels(["M3", "M4", "M5", "M6", "M7"], (1.0, 0.0, 0.0), 80)
    assert _run_corners(corners + orange + red, legend_corner=BLUE) == ["1", "2", "3"]


def test_ac8_tall_red_m_a3_road_label_is_not_a_post():
    from app.services.trackmap_pure.extract_corner_labels import extract_corner_labels

    corners = _labels(["1", "2", "3"], BLUE)
    posts = _labels(["M1", "M2"], (1.0, 0.496, 0.0), 50)
    road = sup.string("M      A3", (50, 50, 70, 80.8), (1.0, 0.0, 0.0))
    state = _corner_state(corners + posts + [road], legend_corner=BLUE)
    out = extract_corner_labels(state)
    assert sorted(c["text"] for c in out["trackObject"]["cornerLabels"]) == ["1", "2", "3"]
    assert any(o is road for o in out["elementsObject"])



def _panel(label, angle_deg, colour=(1.0, 0.0, 0.0)):
    import math
    cx = 300 + 100 * math.cos(math.radians(angle_deg))
    cy = 300 + 100 * math.sin(math.radians(angle_deg))
    bbox = [cx - 9.6, cy - 4.8, cx + 9.6, cy + 4.8]
    rect = {"type": "LTRect", "bbox": bbox, "fill": False, "stroke": True,
            "stroking_color": colour, "non_stroking_color": (1.0, 1.0, 0.0),
            "pts": [(bbox[0], bbox[1]), (bbox[2], bbox[1]), (bbox[2], bbox[3]), (bbox[0], bbox[3])]}
    txt = sup.string(label, (cx - 3, cy - 3, cx + 3, cy + 3), colour)
    return [rect, txt]


def _run_sectors(labels):
    from app.services.trackmap_pure.extract_marshall_sectors import (
        extract_marshall_sectors,
    )

    elements = []
    for i, label in enumerate(labels):
        elements += _panel(label, 10 + i * 40)
    state = {"trackObject": {"legend": {"marshallPanelIcon": {"colour": (1.0, 0.0, 0.0)},
                                        "marshallPanelLabel": {"colour": (1.0, 0.0, 0.0)}},
                             "centerline": sup.circle_centerline(),
                             "controlLinePosition": {"x": 400.0, "y": 300.0}},
             "elementsObject": elements}
    return extract_marshall_sectors(state)["trackObject"]


def test_ac5_pe_panel_is_not_a_marshal_sector():
    out = _run_sectors(["1", "2", "PE", "3", "4"])
    assert sorted(p["number"] for p in out["marshallSector"]) == ["1", "2", "3", "4"]
    assert "PE" not in str(out["marshallSector"])


def test_ac5_pe_panel_is_not_in_any_sector_output_field():
    out = _run_sectors(["1", "2", "PE", "3"])
    for key in ("marshallSector", "marshallSectorValidation", "marshallSectorWarnings", "marshallSectorNotes"):
        assert "PE" not in str(out.get(key, ""))


@pytest.mark.parametrize("labels", [["1", "2", "5A", "6"], ["01", "02", "03"]])
def test_ac5_digit_leading_labels_with_suffix_or_zero_pad_are_sectors(labels):
    out = _run_sectors(labels)
    assert sorted(p["number"] for p in out["marshallSector"]) == sorted(labels)


@pytest.mark.parametrize("label", ["PE", "PX", "A1", "X"])
def test_ac5_labels_not_starting_with_a_digit_are_excluded(label):
    out = _run_sectors(["1", "2", label, "3"])
    assert label not in [p["number"] for p in out["marshallSector"]]


def test_ac4_red_stroke_rect_with_red_number_found_without_yellow_fill_given_default_legend():
    out = _run_sectors(["1", "2", "3"])
    assert len(out["marshallSector"]) == 3



def _module_constants():
    pkg = importlib.import_module(PURE_PKG)
    found = {}
    for info in pkgutil.iter_modules(pkg.__path__):
        mod = importlib.import_module(f"{PURE_PKG}.{info.name}")
        for name, value in vars(mod).items():
            if name.isupper() or (name.startswith("_") and name[1:].isupper()):
                found[f"{info.name}.{name}"] = value
    return found


def _numbers(value):
    if isinstance(value, dict):
        return [n for v in value.values() for n in _numbers(v)]
    if isinstance(value, (tuple, list, set)):
        return [n for v in value for n in _numbers(v)]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return [float(value)]
    return []


@pytest.mark.parametrize("kind, name_re, needed", [
    ("corner label", r"CORNER.*RANGE", {0.25, 0.75}),
    ("straight-mode low grip", r"LOW_?GRIP.*RANGE", {0.25, 0.75}),
    ("marshal post", r"POST.*RANGE", {0.75, 0.25}),
    ("panel red", r"PANEL_?RED.*RANGE|RED.*PANEL.*RANGE", {0.75, 0.25}),
    ("panel yellow", r"PANEL_?YELLOW.*RANGE|YELLOW.*PANEL.*RANGE", {0.75, 0.5}),
])
def test_ac9_default_colour_range_is_a_named_module_constant(kind, name_re, needed):
    consts = _module_constants()
    hits = {k: v for k, v in consts.items()
            if re.search(name_re, k.split(".", 1)[1].lstrip("_"))}
    assert hits, f"no module-level constant matching /{name_re}/ for the {kind} range"
    assert any(needed <= set(_numbers(v)) for v in hits.values()), \
        f"{kind}: constants {sorted(hits)} do not carry thresholds {sorted(needed)}"
