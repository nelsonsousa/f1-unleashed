import logging

import pytest

from app.services.circuit_map_match import contains_circuit_map, is_circuit_map_label
from app.services.trackmap import pdf_cover_extractor as pce
from app.services.trackmap.extraction_pipeline import _stage2_title_subtitle
from app.services.trackmap_pure import filter_footer as ff
from app.services.trackmap_pure import filter_header as fh


@pytest.mark.parametrize("text", [
    "Circuit Map", "CIRCUIT MAP", "circuit map", "circuit  map", "Circuit\xa0Map",
    "Circuit \t Map", "FIA Circuit Map and Pit Lane",
])
def test_matcher_accepts_every_spelling(text):
    assert contains_circuit_map(text)


@pytest.mark.parametrize("text", ["Circuitmap", "Circuit", "Map Circuit", "", "Circuit - Map"])
def test_matcher_rejects_near_misses(text):
    assert not contains_circuit_map(text)


@pytest.mark.parametrize("text", [
    "Circuit Map", " CIRCUIT MAP ", "circuit  map", "Circuit\xa0Map",
])
def test_label_matcher_accepts_a_line_that_is_only_the_label(text):
    assert is_circuit_map_label(text)


@pytest.mark.parametrize("text", [
    "TitleCircuit\xa0Map,\xa0Pit\xa0Lane\xa0Drawing\xa0and\xa0Emergency\xa0Exits\xa0Map",
    "Circuitmap", "",
])
def test_label_matcher_rejects_a_line_that_merely_contains_it(text):
    assert not is_circuit_map_label(text)


def _c(text, x0, y0, y1):
    return pce.Char(text, x0, y0, x0 + 6, y1)


def _row(text, x0, y0, y1):
    return [_c(ch, x0 + 6 * i, y0, y1) for i, ch in enumerate(text)]


def test_cover_title_derived_when_separator_sits_on_another_baseline():
    chars = (_row("FORMULA 1 US GRAND PRIX 2026", 20, 718.1, 729.3)
             + _row(" - ", 200, 715.0, 728.0)
             + _row("Austin", 220, 718.1, 729.3)
             + _row("Circuit Map", 20, 690.0, 701.0))
    assert pce.extract_circuit_map_title(chars) == ("FORMULA 1 US GRAND PRIX 2026", "Austin")


def test_cover_title_without_separator_returns_highest_band_and_no_location(caplog):
    chars = _row("Plain Title", 20, 718.1, 729.3) + _row("Circuit Map", 20, 690.0, 701.0)
    with caplog.at_level(logging.WARNING):
        assert pce.extract_circuit_map_title(chars) == ("Plain Title", None)
    assert "no name/location separator" in caplog.text


def test_cover_title_of_empty_page_raises():
    with pytest.raises(ValueError):
        pce.extract_circuit_map_title([])


def test_find_circuit_map_page_uses_the_matcher_on_any_line():
    pages = [_row("Cover", 20, 700.0, 711.0),
             _row("Banner", 20, 760.0, 771.0) + _row("CIRCUIT  MAP", 20, 690.0, 701.0)]
    assert pce.find_circuit_map_page(pages) == 1
    cover = _row("TitleCircuit Map, Pit Lane Drawing", 20, 700.0, 711.0)
    assert pce.find_circuit_map_page([cover] + pages) == 2
    assert pce.find_circuit_map_page(pages[:1]) is None


def test_stage2_claims_circuit_map_string_in_any_spelling():
    class Pool:
        def __init__(self):
            self.strings = {1: {"text": "circuit  map"}}

        def claim_strings(self, stage, items):
            pass

    class Page:
        circuit_name = "X"
        circuit_location = "Y"
        page_index = 3

    pool = Pool()
    result = _stage2_title_subtitle(pool, Page())
    assert result.subtitle_string == {"text": "circuit  map"}
    assert result.title_string is None


def _s(text, y0, y1=None):
    return {"text": text, "bbox": [20, y0, 100, y1 if y1 is not None else y0 + 11]}


def test_header_without_circuit_map_string_raises():
    with pytest.raises(ValueError, match="no string containing"):
        fh.filter_header({"trackObject": {}, "elementsObject": [_s("a - b", 700), _s("body", 300)]})


def test_header_without_separator_in_any_band_raises():
    state = {"trackObject": {}, "elementsObject": [_s("Title", 700), _s("Circuit Map", 680)]}
    with pytest.raises(ValueError, match="no name/location separator"):
        fh.filter_header(state)


def test_header_title_band_is_found_below_a_banner_without_separator():
    state = {"trackObject": {}, "elementsObject": [
        _s("banner", 760), _s("Name - Place", 710), _s("CIRCUIT MAP", 680), _s("body", 300)]}
    out = fh.filter_header(state)
    assert (out["trackObject"]["eventOfficialName"], out["trackObject"]["trackLocation"]) == ("Name", "Place")
    assert [e["text"] for e in out["elementsObject"]] == ["body"]


def test_footer_cut_uses_copyright_only():
    state = {"trackObject": {"k": 1}, "elementsObject": [
        _s("body", 300), _s("(c) FIA", 5, 15), _s("page 1", 1, 8)]}
    out = ff.filter_footer(state)
    assert [e["text"] for e in out["elementsObject"]] == ["body"]


def test_stage2_skips_strings_without_circuit_map_before_the_match():
    class Pool:
        def __init__(self):
            self.strings = {1: {"text": "LEGEND"}, 2: {"text": "CIRCUIT MAP"}}

        def claim_strings(self, stage, items):
            pass

    class Page:
        circuit_name = "X"
        circuit_location = "Y"
        page_index = 3

    assert _stage2_title_subtitle(Pool(), Page()).subtitle_string == {"text": "CIRCUIT MAP"}


def test_document_listing_keeps_only_titles_with_circuit_map_in_any_spelling():
    from unittest import mock

    from app.services import document_service

    class Parser:
        def __init__(self):
            self.docs = [
                {"title": "Competition Notes - CIRCUIT  MAP", "href": "/a.pdf", "date": "d"},
                {"title": "Event Notes", "href": "/b.pdf", "date": "d"},
            ]

        def feed(self, html):
            pass

    with mock.patch.object(document_service, "_fetch", return_value=""), \
         mock.patch.object(document_service, "_DocumentRowParser", Parser), \
         mock.patch.object(document_service, "_parse_published_date", return_value="2026-01-01"):
        result = document_service.list_circuit_map_documents("/season", "Austin Grand Prix")
    assert [c["href"] for c in result["candidates"]] == ["https://www.fia.com/a.pdf"]


def _fake_pages(monkeypatch, count):
    from app.services import track_map_validator as tmv

    class Dev:
        def __init__(self, *a, **k):
            pass

        def get_result(self):
            return []

    class Interp:
        def __init__(self, *a, **k):
            pass

        def process_page(self, page):
            pass

    monkeypatch.setattr(tmv.PDFPage, "get_pages", staticmethod(lambda fh: iter(range(count))))
    monkeypatch.setattr(tmv, "PDFPageAggregator", Dev)
    monkeypatch.setattr(tmv, "PDFPageInterpreter", Interp)
    return tmv


def test_validator_gives_up_after_the_page_cap(monkeypatch, tmp_path):
    tmv = _fake_pages(monkeypatch, 5)
    monkeypatch.setattr(tmv, "_MAP_PAGE_SCAN_MAX_PAGES", 2)
    p = tmp_path / "x.pdf"
    p.write_bytes(b"x")
    assert tmv.validate_track_map_pdf(p).ok is False


def test_validator_gives_up_after_the_scan_timeout(monkeypatch, tmp_path):
    tmv = _fake_pages(monkeypatch, 5)
    monkeypatch.setattr(tmv, "_MAP_PAGE_SCAN_TIMEOUT_S", -1.0)
    p = tmp_path / "x.pdf"
    p.write_bytes(b"x")
    assert tmv.validate_track_map_pdf(p).reason == tmv.REJECT_NO_MAP_PAGE
