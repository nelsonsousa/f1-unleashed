"""Brazil trackmap legend fallback."""
import json
import os
import re
import tempfile
from pathlib import Path

import pytest

from tests import _trackmap_brazil_support as sup

TOL_PT = 3.0


@pytest.fixture(scope="module")
def brazil():
    return sup.brazil_pdf()


@pytest.fixture(scope="module")
def australia():
    return sup.australia_pdf()


def _near(pos, xy):
    return abs(pos["x"] - xy[0]) <= TOL_PT and abs(pos["y"] - xy[1]) <= TOL_PT


def test_ac1_build_track_map_brazil_completes_with_svg_and_metadata(brazil):
    from app.services.trackmap_pure.build_track_map import build_track_map

    svg, metadata = build_track_map(str(brazil))
    assert isinstance(svg, str) and "<svg" in svg
    assert metadata and metadata["length_m"] > 0


def test_ac2_brazil_straight_mode_has_exactly_two_normal_grip_zones(brazil):
    _svg, metadata = sup.build(str(brazil))
    sm = metadata["straight_mode_zones"]
    assert sm["normal_grip"]["count"] == 2
    assert sm["low_grip"]["count"] == 2
    kinds = [m for m in metadata["track_markers"] if m["kind"] == "straight_mode_start"]
    assert len(kinds) == 4


def test_ac3_extract_legend_blank_fia_row_defaults_to_red(brazil):
    from app.services.trackmap_pure.extract_legend import extract_legend

    out = extract_legend(sup.state_before_legend(brazil))
    legend = out["trackObject"]["legend"]
    assert tuple(legend["marshallPanelIcon"]["colour"]) == (1, 0, 0)
    assert tuple(legend["marshallPanelLabel"]["colour"]) == (1, 0, 0)


def test_ac3_extract_legend_row_with_rect_and_digit_keeps_legend_values(australia):
    from app.services.trackmap_pure.extract_legend import extract_legend

    legend = extract_legend(sup.state_before_legend(australia))["trackObject"]["legend"]
    assert tuple(legend["marshallPanelIcon"]["colour"]) == (1, 0, 0)
    assert tuple(legend["marshallPanelLabel"]["colour"]) == (1, 0, 0)
    assert legend["marshallPanelIcon"].get("objects")


def test_ac4_brazil_has_16_numbered_panels_each_inside_a_red_stroke_rect(brazil):
    to = sup.track_object(brazil)
    panels = to["marshallSector"]
    rects = [o for o in sup.state_before(brazil, "extract_marshall_sectors")["elementsObject"]
             if "text" not in o and o.get("stroke") and not o.get("fill")
             and len(o.get("pts", [])) in (4, 5)
             and tuple(o.get("stroking_color") or ()) == (1.0, 0.0, 0.0)
             and (o["bbox"][2] - o["bbox"][0]) >= 2 and (o["bbox"][3] - o["bbox"][1]) >= 2]
    assert len(rects) == 17
    assert len(panels) == 16
    for p in panels:
        raw = p["rawPosition"]
        assert any(r["bbox"][0] - 60 <= raw["x"] <= r["bbox"][2] + 60
                   and r["bbox"][1] - 60 <= raw["y"] <= r["bbox"][3] + 60 for r in rects)


def test_ac5_brazil_marshal_sectors_are_1_to_16_without_pe(brazil):
    to = sup.track_object(brazil)
    numbers = [p["number"] for p in to["marshallSector"]]
    assert sorted(numbers, key=int) == [str(i) for i in range(1, 17)]
    assert "PE" not in numbers
    _svg, metadata = sup.build(str(brazil))
    labels = [m["label"] for m in metadata["track_markers"]
              if m["kind"] == "marshal_sector_boundary"]
    assert len(labels) == 16
    assert "PE" not in labels
    assert "PE" not in json.dumps(to["marshallSector"])


def test_ac10_brazil_corner_labels_are_1_to_15_in_track_order(brazil):
    to = sup.track_object(brazil)
    texts = [c["text"] for c in to["cornerLabels"]]
    assert sorted(texts, key=lambda t: int(re.match(r"\d+", t).group())) == [str(i) for i in range(1, 16)]
    assert all(re.fullmatch(r"\d+[A-Z]?", t) for t in texts)
    ints = [int(t) for t in texts]
    k = ints.index(1)
    rot = ints[k:] + ints[:k]
    assert rot == list(range(1, 16)) or [rot[0]] + rot[:0:-1] == list(range(1, 16))


def test_ac10_brazil_corner_labels_are_the_blue_strings_on_the_map(brazil):
    to = sup.track_object(brazil)
    state = sup.state_before(brazil, "extract_corner_labels")
    blue = [s for s in state["elementsObject"] if "text" in s and s.get("color") == (0, 0.246, 1)
            and re.fullmatch(r"\d+[A-Z]?", s["text"].strip())]
    assert sorted(s["text"].strip() for s in blue) == sorted(c["text"] for c in to["cornerLabels"])
    assert len(blue) == 15


def test_ac11_brazil_t_sc1_sc2_resolved_at_expected_positions(brazil):
    tm = sup.track_object(brazil)["trackMarkers"]
    assert tm["T"] is not None and _near(tm["T"]["position"], (194.1, 203.9))
    assert _near(tm["SC1"]["position"], (143.4, 453.9))
    assert _near(tm["SC2"]["position"], (414.5, 313.0))
    for k in ("SC1", "SC2"):
        assert set(tm[k]) >= {"position", "source", "arcLengthM"}
    assert "T" not in sup.track_object(brazil).get("trackMarkerAmbiguity", {})


def test_ac11_brazil_metadata_lists_sc_markers_and_svg_renders_them(brazil):
    svg, metadata = sup.build(str(brazil))
    by_kind = {m["kind"]: m for m in metadata["track_markers"]}
    assert by_kind["sc1"]["label"] == "SC1" and by_kind["sc2"]["label"] == "SC2"
    assert "station_m" in by_kind["sc1"] and "station_m" in by_kind["sc2"]
    assert "sc-line-1" in svg and "sc-line-2" in svg and "scline" in svg


def test_ac11_brazil_sc_triangles_removed_from_element_pool(brazil):
    after = sup.state_before(brazil, "extract_overtake_markers")["elementsObject"]
    tm = sup.track_object(brazil)["trackMarkers"]
    for key in ("T", "SC1", "SC2"):
        p = tm[key]["position"]
        left = [o for o in after if "text" not in o and o.get("fill") and o.get("non_stroking_color") == 0.0
                and len(o.get("pts", [])) == 3
                and abs((o["bbox"][0] + o["bbox"][2]) / 2 - p["x"]) < 12
                and abs((o["bbox"][1] + o["bbox"][3]) / 2 - p["y"]) < 12]
        assert left == []


def test_ac11_brazil_s1_s2_unchanged_by_sc_split(brazil):
    tm = sup.track_object(brazil)["trackMarkers"]
    assert tm["S1"]["source"] == "detected" and tm["S2"]["source"] == "detected"


def test_ac11_unresolvable_sc_assignment_is_not_guessed(brazil):
    from app.services.trackmap_pure.extract_markers import extract_markers

    state = sup.state_before(brazil, "extract_markers")
    state["elementsObject"] = [o for o in state["elementsObject"]
                               if not ("text" in o and o["text"].strip() in {"SC1", "SC2", "T"})]
    try:
        out = extract_markers(state)["trackObject"]
    except ValueError:
        return
    assert out.get("trackMarkerAmbiguity"), "SC/T assignment guessed without labels"


def test_ac12_pages_without_sc_labels_gain_only_none_sc_keys(australia):
    to = sup.track_object(australia)
    tm = to["trackMarkers"]
    assert "SC1" in tm and tm["SC1"] is None
    assert "SC2" in tm and tm["SC2"] is None
    assert tm["T"] is not None
    _svg, metadata = sup.build(str(australia))
    assert not [m for m in metadata["track_markers"] if m["kind"] in ("sc1", "sc2")]
    assert "T" not in to.get("trackMarkerAmbiguity", {})


def test_ac13_brazil_assembly_sanity(brazil):
    _svg, metadata = sup.build(str(brazil))
    assert metadata["cardinality"]["marshal_lights"] == 16
    assert metadata["corner_count"] == 15
    assert metadata["straight_mode_zones"]["normal_grip"]["count"] + \
        metadata["straight_mode_zones"]["low_grip"]["count"] == 4
    kinds = {m["kind"] for m in metadata["track_markers"]}
    assert {"sf", "s1", "s2", "speed_trap", "sc1", "sc2"} <= kinds


BASELINE_DIR = Path(os.environ.get("TRACKMAP_BASELINE_DIR") or Path(tempfile.gettempdir()) / "trackmap-baseline")


def test_ac15_reference_pdfs_match_unfixed_baseline_byte_for_byte():
    from tests.helpers import trackmap_baseline as tb

    if not BASELINE_DIR.exists():
        pytest.skip(f"baseline not captured at {BASELINE_DIR}; run "
                    "python -m tests.helpers.trackmap_baseline capture <dir> on unfixed code")
    missing = [n for n in tb.REF15 if not (tb.REFERENCE_DIR / n).exists()]
    if missing:
        pytest.skip(f"reference PDFs missing: {missing}")
    assert tb.compare(BASELINE_DIR, [n for n in tb.REF15 if n not in KNOWN_CHANGED_REF15]) == 0


KNOWN_CHANGED_REF15 = {
    "2026-bahrain-gp-circuit-map-doc5.pdf",
    "2026-italy-gp-circuit-map-doc6.pdf",
}


NEW_PDFS = {
    "2026-azerbaijan-gp-circuit-map-doc8.pdf": (),
    "2026-singapore-gp-circuit-map-doc7.pdf": ("SC1", "SC2"),
    "2026-united-states-gp-circuit-map-doc7.pdf": ("SC1",),
    "2026-mexico-gp-circuit-map-doc7.pdf": ("SC1", "SC2"),
}


@pytest.mark.parametrize("name", sorted(NEW_PDFS))
def test_extra_new_2026_pdfs_resolve_t_and_capture_exactly_the_sc_markers_they_label(name):
    """Extra new 2026 pdfs resolve t and capture exactly the sc markers they label."""
    pdf = sup.REFERENCE_DIR / name
    if not pdf.exists():
        pytest.skip(f"missing {pdf}")
    tm = sup.track_object(pdf)["trackMarkers"]
    assert tm["T"] is not None
    assert "T" not in sup.track_object(pdf).get("trackMarkerAmbiguity", {})
    for key in ("SC1", "SC2"):
        assert (tm.get(key) is not None) == (key in NEW_PDFS[name]), key
