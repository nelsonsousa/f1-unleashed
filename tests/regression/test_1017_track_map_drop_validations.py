"""1017 track map drop validations."""

import inspect

import pytest

from app.services import track_map_validator as tmv
from app.services.trackmap.page_object_extractor import extract_full_circuit_map_page
from app.services.trackmap_pure import filter_footer as ff
from app.services.trackmap_pure import filter_header as fh

TITLE_NAME = "FORMULA 1 MSC CRUISES UNITED STATES GRAND PRIX 2026"
TITLE_LOCATION = "Austin"


def _pdf_bytes(ops, n_paths=0):
    """Pdf bytes."""
    parts = ["BT"]
    for font, size, x, y, text in ops:
        parts.append(f"/{font} {size} Tf 1 0 0 1 {x} {y} Tm ({text}) Tj")
    parts.append("ET")
    for i in range(n_paths):
        x = 20 + (i % 500)
        parts.append(f"{x} 100 m {x + 1} {200 + i % 300} l S")
    stream = "\n".join(parts).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
         b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>"),
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)


def _write(tmp_path, ops, n_paths=0, name="doc.pdf"):
    p = tmp_path / name
    p.write_bytes(_pdf_bytes(ops, n_paths))
    return p


def _s(text, x0, y0, x1=None, y1=None):
    x1 = x1 if x1 is not None else x0 + 5 * len(text)
    y1 = y1 if y1 is not None else y0 + 11
    return {"text": text, "bbox": [x0, y0, x1, y1]}


def _austin_state(dash_y0):
    """Austin state."""
    elements = [
        _s("FORMULA 1 MSC CRUISES UNITED STATES GRAND PRIX 2026", 20, 718.1, 300, 729.3),
        _s(" - ", 300, dash_y0, 306, dash_y0 + 12),
        _s("Austin", 306, 718.1, 340, 729.3),
        _s("Circuit Map", 20, 690.0, 100, 701.0),
        _s("body text one", 20, 400.0, 100, 411.0),
        _s("body text two", 20, 300.0, 100, 311.0),
    ]
    return {"trackObject": {"k": "v"}, "elementsObject": elements}


def _texts(state):
    return [e["text"] for e in state["elementsObject"]]



@pytest.mark.parametrize("dash_y0", [
    716.0,
    721.0,
])
def test_ac1_filter_header_accepts_title_split_in_two_fonts(dash_y0):
    assert abs(dash_y0 - 718.1) > fh.HEADER_Y_TOLERANCE
    out = fh.filter_header(_austin_state(dash_y0))
    assert out["trackObject"]["eventOfficialName"] == TITLE_NAME
    assert out["trackObject"]["trackLocation"] == TITLE_LOCATION
    assert out["trackObject"]["k"] == "v"


@pytest.mark.parametrize("dash_y0", [716.0, 721.0])
def test_ac1_filter_header_removes_header_strip_keeps_body(dash_y0):
    out = fh.filter_header(_austin_state(dash_y0))
    assert _texts(out) == ["body text one", "body text two"]


def test_ac1_filter_header_circuit_map_line_not_second_from_top_still_cuts_header():
    state = _austin_state(716.0)
    state["elementsObject"].insert(0, _s("2026 extra banner", 20, 760.0, 120, 771.0))
    out = fh.filter_header(state)
    assert "Circuit Map" not in _texts(out)
    assert "body text one" in _texts(out)
    assert "2026 extra banner" not in _texts(out)



def _title_ops(dash_y):
    return [
        ("F1", 11.16, 20, 718.1, "FORMULA 1 MSC CRUISES UNITED STATES GRAND PRIX 2026"),
        ("F2", 12.54, 330, dash_y, " - "),
        ("F1", 11.16, 345, 718.1, "Austin"),
        ("F1", 11.16, 20, 690, "Circuit Map"),
        ("F1", 8, 20, 400, "LEGEND"),
    ]


def test_ac1_control_normal_title_page_is_found(tmp_path):
    p = _write(tmp_path, [
        ("F1", 11.16, 20, 718.1, "FORMULA 1 UNITED STATES GRAND PRIX 2026 - Austin"),
        ("F1", 11.16, 20, 690, "Circuit Map"),
        ("F1", 8, 20, 400, "LEGEND"),
    ])
    assert extract_full_circuit_map_page(str(p)).page_index == 0


@pytest.mark.parametrize("dash_y", [715.0, 721.0])
def test_ac1_extractor_accepts_page_whose_second_line_is_a_lone_dash(tmp_path, dash_y):
    p = _write(tmp_path, _title_ops(dash_y))
    assert extract_full_circuit_map_page(str(p)).page_index == 0


def test_ac1_extractor_identifies_page_by_circuit_map_string_not_by_line_position(tmp_path):
    ops = [("F1", 11.16, 20, 760, "Some banner line")] + _title_ops(715.0)
    p = _write(tmp_path, ops)
    assert extract_full_circuit_map_page(str(p)).page_index == 0


def test_ac3_extractor_raises_when_no_page_has_circuit_map(tmp_path):
    p = _write(tmp_path, [
        ("F1", 11.16, 20, 718.1, "FORMULA 1 UNITED STATES GRAND PRIX 2026 - Austin"),
        ("F1", 11.16, 20, 690, "Bulletin"),
    ])
    with pytest.raises(ValueError, match="no circuit-map page"):
        extract_full_circuit_map_page(str(p))



HEADER = ("2026 SINGAPORE GRAND PRIX 09 - 11 October 2026 "
          "FORMULA 1 SINGAPORE AIRLINES SINGAPORE GRAND PRIX 2026 - Marina Bay LEGEND CONTROL LINE")
MANY_PATHS = 2100


def _validate(path, **kw):
    """Validate."""
    accepted = inspect.signature(tmv.validate_track_map_pdf).parameters
    args = {"year": 2026, "event_name": "Singapore Grand Prix",
            "expected_location": "Singapore"}
    args.update(kw)
    return tmv.validate_track_map_pdf(path, **{k: v for k, v in args.items() if k in accepted})


def _doc(tmp_path, text, n_paths=MANY_PATHS, label="Circuit Map"):
    ops = [("F1", 8, 20, 700, text)]
    if label is not None:
        ops.append(("F1", 8, 20, 650, label))
    return _write(tmp_path, ops, n_paths)


def test_ac2_control_matching_event_with_full_structure_is_accepted(tmp_path):
    r = _validate(_doc(tmp_path, HEADER))
    assert r.ok, (r.reason, r.detail)


def test_ac2_wrong_year_is_accepted(tmp_path):
    r = _validate(_doc(tmp_path, HEADER), year=2025)
    assert r.ok, (r.reason, r.detail)


def test_ac2_wrong_event_name_is_accepted(tmp_path):
    r = _validate(_doc(tmp_path, HEADER), event_name="Monaco Grand Prix")
    assert r.ok, (r.reason, r.detail)


def test_ac2_different_dates_in_pdf_are_accepted(tmp_path):
    from datetime import datetime, timezone
    r = _validate(_doc(tmp_path, HEADER),
                  event_start=datetime(2026, 3, 1, tzinfo=timezone.utc),
                  event_end=datetime(2026, 3, 3, tzinfo=timezone.utc))
    assert r.ok, (r.reason, r.detail)


def test_ac2_different_location_is_accepted(tmp_path):
    r = _validate(_doc(tmp_path, HEADER), expected_location="Monte Carlo")
    assert r.ok, (r.reason, r.detail)


def test_ac2_year_event_dates_all_different_with_only_circuit_map_text_is_accepted(tmp_path):
    r = _validate(_doc(tmp_path, "", n_paths=0), year=1999, event_name="Imaginary Grand Prix")
    assert r.ok, (r.reason, r.detail)
    assert r.page == 0


def test_ac2_page_without_control_line_label_is_accepted(tmp_path):
    r = _validate(_doc(tmp_path, HEADER.replace("CONTROL LINE", "FINISH MARK")))
    assert r.ok, (r.reason, r.detail)


def test_ac2_page_with_few_vector_paths_is_accepted(tmp_path):
    r = _validate(_doc(tmp_path, HEADER, n_paths=50))
    assert r.ok, (r.reason, r.detail)


def test_ac2_reported_page_is_the_first_page_containing_circuit_map(tmp_path):
    r = _validate(_doc(tmp_path, "", n_paths=0))
    assert r.ok and r.page == 0


def test_ac3_pdf_without_circuit_map_text_is_rejected(tmp_path):
    r = _validate(_doc(tmp_path, "2026 SINGAPORE GRAND PRIX Bulletin LEGEND CONTROL LINE", label=None))
    assert not r.ok
    assert r.page is None


def test_ac3_circuit_map_only_inside_a_longer_line_is_rejected(tmp_path):
    cover = "TitleCircuit Map, Pit Lane Drawing and Emergency Exits Map"
    r = _validate(_doc(tmp_path, cover, label=None))
    assert not r.ok
    assert r.page is None


def test_ac3_empty_page_pdf_is_rejected(tmp_path):
    p = _write(tmp_path, [("F1", 8, 20, 700, " ")])
    r = _validate(p)
    assert not r.ok



def _footer_state(with_copyright=True, with_ceiling=True, copyright_y0=20.0,
                  ceiling_y0=60.0):
    elements = [_s("body text", 20, 400.0)]
    if with_ceiling:
        elements.append(_s("Circuit centreline length", 20, ceiling_y0, 150, ceiling_y0 + 10))
    if with_copyright:
        elements.append(_s("© 2026 Formula One", 20, copyright_y0, 150, copyright_y0 + 8))
    return {"trackObject": {"k": "v"}, "elementsObject": elements}


def test_ac4_control_complete_footer_is_cut(tmp_path):
    out = ff.filter_footer(_footer_state())
    assert _texts(out) == ["body text", "Circuit centreline length"]


def test_ac4_missing_copyright_does_not_raise_and_cuts_nothing():
    state = _footer_state(with_copyright=False)
    out = ff.filter_footer(state)
    assert _texts(out) == _texts(state)
    assert out["trackObject"] == {"k": "v"}


def test_ac4_missing_ceiling_label_does_not_raise_and_body_is_kept():
    out = ff.filter_footer(_footer_state(with_ceiling=False))
    assert "body text" in _texts(out)
    assert "© 2026 Formula One" not in _texts(out)


def test_ac4_threshold_above_ceiling_does_not_raise_and_body_is_kept():
    state = _footer_state(copyright_y0=80.0, ceiling_y0=30.0)
    out = ff.filter_footer(state)
    assert "body text" in _texts(out)
    assert out["trackObject"] == {"k": "v"}


def test_ac4_no_strings_at_all_does_not_raise():
    out = ff.filter_footer({"trackObject": {}, "elementsObject": []})
    assert out == {"trackObject": {}, "elementsObject": []}



SPELLINGS = ["Circuit Map", "CIRCUIT MAP", "circuit  map", "Circuit\u00a0Map"]


def _pdf_label(label):
    return label.replace("\u00a0", "\xa0")


@pytest.mark.parametrize("label", SPELLINGS)
def test_ac7_filter_header_cuts_at_any_spelling_of_circuit_map(label):
    state = _austin_state(716.0)
    for e in state["elementsObject"]:
        if e["text"] == "Circuit Map":
            e["text"] = label
    out = fh.filter_header(state)
    assert _texts(out) == ["body text one", "body text two"]
    assert out["trackObject"]["eventOfficialName"] == TITLE_NAME
    assert out["trackObject"]["trackLocation"] == TITLE_LOCATION


@pytest.mark.parametrize("label", SPELLINGS)
def test_ac7_extractor_finds_page_at_any_spelling_of_circuit_map(tmp_path, label):
    p = _write(tmp_path, [
        ("F1", 11.16, 20, 718.1, "FORMULA 1 UNITED STATES GRAND PRIX 2026 - Austin"),
        ("F1", 11.16, 20, 690, _pdf_label(label)),
        ("F1", 8, 20, 400, "LEGEND"),
    ])
    assert extract_full_circuit_map_page(str(p)).page_index == 0


@pytest.mark.parametrize("label", SPELLINGS)
def test_ac7_validator_accepts_any_spelling_of_circuit_map(tmp_path, label):
    r = _validate(_doc(tmp_path, HEADER, label=_pdf_label(label)))
    assert r.ok, (r.reason, r.detail)
    assert r.page == 0


def test_ac7_validator_rejects_circuit_and_map_not_separated_by_whitespace(tmp_path):
    r = _validate(_doc(tmp_path, HEADER, label="Circuitmap"))
    assert not r.ok


@pytest.mark.parametrize("label", SPELLINGS)
def test_ac7_filter_header_spelling_alone_with_plain_title_line(label):
    state = {"trackObject": {}, "elementsObject": [
        _s("FORMULA 1 UNITED STATES GRAND PRIX 2026 - Austin", 20, 718.1, 300, 729.3),
        _s(label, 20, 690.0, 100, 701.0),
        _s("body", 20, 400.0, 60, 411.0),
    ]}
    out = fh.filter_header(state)
    assert _texts(out) == ["body"]
    assert out["trackObject"]["trackLocation"] == "Austin"
