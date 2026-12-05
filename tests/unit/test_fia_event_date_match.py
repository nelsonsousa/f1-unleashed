"""Fia event date match."""
from html import escape
from unittest import mock
from urllib.parse import quote

import pytest

from app.services import calendar_service, document_service

YEAR = 2026
BASE = "https://www.fia.com"
SEASON_PATH = ("/documents/championships/fia-formula-one-world-championship-14"
               "/season/season-2026-2072")
SEASON_URL = BASE + SEASON_PATH
EVENT_PREFIX = SEASON_PATH + "/event/"

CM_TITLE = "Doc 7 - Competition Notes - Circuit Map, Pit Lane Drawing"
OTHER_TITLE = "Doc 3 - Stewards Decision - Car 44"


def _sessions(start, end, extra=()):
    out = [{"session_type": "Practice 1", "start_utc": start, "end_utc": start, "location": "X"}]
    for s, e in extra:
        out.append({"session_type": "Mid", "start_utc": s, "end_utc": e, "location": "X"})
    out.append({"session_type": "Race", "start_utc": end, "end_utc": end, "location": "X"})
    return out


def _event(name, first, last, extra=()):
    return {"event_name": name, "sessions": _sessions(first, last, extra)}


@pytest.fixture
def calendar(tmp_path, monkeypatch):
    monkeypatch.setattr(calendar_service, "CACHE_DIR", tmp_path)

    def write(events):
        calendar_service._save_store(YEAR, {"events": events, "last_updated_utc": None})
    return write


def _season_page(options):
    opts = "".join('<option value="%s">%s</option>' % (escape(v), escape(t)) for v, t in options)
    return ('<html><body><select name="event"><option value="">Event</option>%s</select>'
            '</body></html>' % opts)


def _event_page(rows):
    body = "".join(
        '<li><a href="/system/files/decision-document/%s"><div class="title">%s</div>'
        '<span class="date-display-single">%s</span></a></li>' % (f, escape(t), d)
        for f, t, d in rows)
    return "<html><body><ul>%s</ul></body></html>" % body


class FakeSite:
    """Fake site."""

    def __init__(self, options, pages, season_html=None):
        self.requests = []
        self.pages = {BASE + v: _event_page(rows) for v, rows in pages.items()}
        self.pages[SEASON_URL] = season_html if season_html is not None else _season_page(
            [(v, t) for v, t in options])

    def fetch(self, url):
        self.requests.append(url)
        if url in self.pages:
            return self.pages[url]
        raise RuntimeError("curl failed (exit 22) fetching %s: 500" % url)


def _run(site, event_name):
    with mock.patch.object(document_service, "_fetch", side_effect=site.fetch), \
            mock.patch.object(document_service, "_discover_season_path",
                              return_value=SEASON_PATH):
        return document_service.find_circuit_map_documents(YEAR, event_name)


def _opt(slug):
    return EVENT_PREFIX + slug



SPA_CAL = [
    _event("British Grand Prix", "2026-07-03T11:30:00Z", "2026-07-05T15:00:00Z"),
    _event("Belgian Grand Prix", "2026-07-17T11:30:00Z", "2026-07-19T15:00:00Z"),
    _event("Hungarian Grand Prix", "2026-07-24T11:30:00Z", "2026-07-26T15:00:00Z"),
]


def _spa_site(extra_rows=(), ardennes_rows=None):
    ard = ardennes_rows if ardennes_rows is not None else [
        ("ardennes_cm.pdf", CM_TITLE, "14.07.26 09:00")]
    return FakeSite(
        options=[(_opt("Ardennes%20Grand%20Prix"), "Ardennes Grand Prix"),
                 (_opt("British%20Grand%20Prix"), "British Grand Prix"),
                 (_opt("Hungarian%20Grand%20Prix"), "Hungarian Grand Prix")],
        pages={_opt("Ardennes%20Grand%20Prix"): list(ard) + list(extra_rows),
               _opt("British%20Grand%20Prix"): [
                   ("british_cm.pdf", CM_TITLE, "08.07.26 10:00")],
               _opt("Hungarian%20Grand%20Prix"): [
                   ("hungary_cm.pdf", CM_TITLE, "15.07.26 10:00")]})


def test_ac2_renamed_event_returns_circuit_map_published_inside_window(calendar):
    calendar(SPA_CAL)
    res = _run(_spa_site(), "Belgian Grand Prix")
    assert res["found"] is True
    assert [c["href"] for c in res["candidates"]] == [
        BASE + "/system/files/decision-document/ardennes_cm.pdf"]
    assert res["selected"]["href"].endswith("ardennes_cm.pdf")


def test_ac2_pages_of_events_that_match_a_calendar_event_are_not_candidates(calendar):
    calendar(SPA_CAL)
    site = _spa_site()
    res = _run(site, "Belgian Grand Prix")
    hrefs = [c["href"] for c in res["candidates"]]
    assert not any("british_cm" in h or "hungary_cm" in h for h in hrefs)
    assert BASE + _opt("British%20Grand%20Prix") not in site.requests
    assert BASE + _opt("Hungarian%20Grand%20Prix") not in site.requests


def test_ac2_candidates_newest_first_and_selected_is_newest(calendar):
    calendar(SPA_CAL)
    site = _spa_site(ardennes_rows=[
        ("old.pdf", CM_TITLE, "10.07.26 08:00"),
        ("new.pdf", CM_TITLE + " (rev 2)", "16.07.26 08:00"),
        ("mid.pdf", CM_TITLE + " (rev 1)", "12.07.26 08:00")])
    res = _run(site, "Belgian Grand Prix")
    assert [c["href"].rsplit("/", 1)[1] for c in res["candidates"]] == [
        "new.pdf", "mid.pdf", "old.pdf"]
    assert res["selected"]["href"].endswith("new.pdf")
    assert res["found"] is True


def test_ac2_non_circuit_map_documents_in_window_are_ignored(calendar):
    calendar(SPA_CAL)
    site = _spa_site(extra_rows=[("steward.pdf", OTHER_TITLE, "15.07.26 12:00")])
    res = _run(site, "Belgian Grand Prix")
    assert [c["href"].rsplit("/", 1)[1] for c in res["candidates"]] == ["ardennes_cm.pdf"]


def test_ac3_and_ac4_boundaries_are_strict_around_previous_end_and_first_session(calendar):
    calendar(SPA_CAL)
    site = _spa_site(ardennes_rows=[
        ("before.pdf", CM_TITLE, "05.07.26 14:59"),
        ("at_end.pdf", CM_TITLE, "05.07.26 15:00"),
        ("just_after.pdf", CM_TITLE, "05.07.26 15:01"),
        ("just_before.pdf", CM_TITLE, "17.07.26 11:29"),
        ("at_start.pdf", CM_TITLE, "17.07.26 11:30"),
        ("after.pdf", CM_TITLE, "17.07.26 11:31")])
    res = _run(site, "Belgian Grand Prix")
    got = sorted(c["href"].rsplit("/", 1)[1] for c in res["candidates"])
    assert got == ["just_after.pdf", "just_before.pdf"]


def test_ac4_circuit_map_outside_window_alone_yields_not_found(calendar):
    calendar(SPA_CAL)
    site = _spa_site(ardennes_rows=[
        ("before.pdf", CM_TITLE, "01.07.26 09:00"),
        ("after.pdf", CM_TITLE, "18.07.26 09:00")])
    res = _run(site, "Belgian Grand Prix")
    assert res["found"] is False
    assert isinstance(res["reason"], str) and res["reason"]


def test_ac3_previous_event_is_latest_end_before_start_not_listing_order_or_first_session(
        calendar):
    calendar([
        _event("Later Grand Prix", "2026-08-07T11:30:00Z", "2026-08-09T15:00:00Z"),
        _event("Target Grand Prix", "2026-07-17T11:30:00Z", "2026-07-19T15:00:00Z"),
        _event("Older Grand Prix", "2026-06-05T11:30:00Z", "2026-06-07T15:00:00Z"),
        _event("Prev Grand Prix", "2026-07-03T11:30:00Z", "2026-07-05T15:00:00Z",
               extra=[("2026-07-04T11:30:00Z", "2026-07-04T12:30:00Z")]),
    ])
    site = FakeSite(
        options=[(_opt("Renamed%20Grand%20Prix"), "Renamed Grand Prix")],
        pages={_opt("Renamed%20Grand%20Prix"): [
            ("during_prev.pdf", CM_TITLE, "04.07.26 20:00"),
            ("after_prev.pdf", CM_TITLE, "06.07.26 09:00")]})
    res = _run(site, "Target Grand Prix")
    assert [c["href"].rsplit("/", 1)[1] for c in res["candidates"]] == ["after_prev.pdf"]


def test_ac3_first_event_of_season_has_no_lower_bound(calendar):
    calendar([
        _event("Opening Grand Prix", "2026-03-06T03:30:00Z", "2026-03-08T07:00:00Z"),
        _event("Second Grand Prix", "2026-03-13T03:30:00Z", "2026-03-15T07:00:00Z"),
    ])
    site = FakeSite(
        options=[(_opt("Renamed%20Grand%20Prix"), "Renamed Grand Prix")],
        pages={_opt("Renamed%20Grand%20Prix"): [
            ("january.pdf", CM_TITLE, "15.01.26 09:00"),
            ("too_late.pdf", CM_TITLE, "06.03.26 04:00")]})
    res = _run(site, "Opening Grand Prix")
    assert [c["href"].rsplit("/", 1)[1] for c in res["candidates"]] == ["january.pdf"]



BRAZIL_CAL = [
    _event("Mexico City Grand Prix", "2026-10-30T18:30:00Z", "2026-11-01T22:00:00Z"),
    _event("Brazilian Grand Prix", "2026-11-06T15:30:00Z", "2026-11-08T19:00:00Z"),
    _event("Las Vegas Grand Prix", "2026-11-19T00:30:00Z", "2026-11-22T06:00:00Z"),
]


def _brazil_site(sp_rows):
    return FakeSite(
        options=[(_opt("Mexico%20City%20Grand%20Prix"), "Mexico City Grand Prix"),
                 (_opt("S%C3%A3o%20Paulo%20Grand%20Prix"), "São Paulo Grand Prix")],
        pages={_opt("Mexico%20City%20Grand%20Prix"): [
                   ("mexico_cm.pdf", CM_TITLE, "29.10.26 10:00")],
               _opt("S%C3%A3o%20Paulo%20Grand%20Prix"): sp_rows})


def test_ac6_brazilian_grand_prix_found_via_sao_paulo_page(calendar):
    calendar(BRAZIL_CAL)
    site = _brazil_site([
        ("sp_cm.pdf",
         "Doc 7 - Competition Notes - Circuit Map, Pit Lane Drawing and Start Positions",
         "05.11.26 23:18")])
    res = _run(site, "Brazilian Grand Prix")
    assert res["found"] is True
    assert res["selected"]["href"] == BASE + "/system/files/decision-document/sp_cm.pdf"
    assert [c["href"] for c in res["candidates"]] == [res["selected"]["href"]]
    assert res["selected"]["published_utc"].startswith("2026-11-05T23:18")


def test_ac5_no_request_is_made_to_a_url_built_from_the_calendar_name(calendar):
    calendar(BRAZIL_CAL)
    site = _brazil_site([("sp_cm.pdf", CM_TITLE, "05.11.26 23:18")])
    _run(site, "Brazilian Grand Prix")
    for url in site.requests:
        assert "Brazilian" not in url
        assert quote("Brazilian Grand Prix") not in url
    assert BASE + _opt("S%C3%A3o%20Paulo%20Grand%20Prix") in site.requests


def test_ac6_brazil_ignores_sao_paulo_documents_from_before_mexico_ended(calendar):
    calendar(BRAZIL_CAL)
    site = _brazil_site([
        ("last_year_like.pdf", CM_TITLE, "01.11.26 22:00"),
        ("sp_cm.pdf", CM_TITLE, "05.11.26 23:18")])
    res = _run(site, "Brazilian Grand Prix")
    assert [c["href"].rsplit("/", 1)[1] for c in res["candidates"]] == ["sp_cm.pdf"]



def test_ac1_name_match_uses_option_value_from_page_and_applies_no_date_filter(calendar):
    calendar(SPA_CAL)
    own = _opt("belgian-gp-9876")
    site = FakeSite(
        options=[(own, "Belgian Grand Prix"),
                 (_opt("Ardennes%20Grand%20Prix"), "Ardennes Grand Prix")],
        pages={own: [("a.pdf", CM_TITLE, "01.01.26 09:00"),
                     ("b.pdf", CM_TITLE, "30.12.26 09:00")],
               _opt("Ardennes%20Grand%20Prix"): [("other.pdf", CM_TITLE, "14.07.26 09:00")]})
    res = _run(site, "Belgian Grand Prix")
    assert res["found"] is True
    assert sorted(c["href"].rsplit("/", 1)[1] for c in res["candidates"]) == ["a.pdf", "b.pdf"]
    assert BASE + own in site.requests
    assert BASE + EVENT_PREFIX + quote("Belgian Grand Prix") not in site.requests


def test_ac1_name_match_is_case_insensitive_and_ignores_calendar_suffix(calendar):
    calendar([_event("Bahrain Grand Prix (Malaysia)", "2026-04-10T11:30:00Z",
                     "2026-04-12T15:00:00Z")])
    own = _opt("bahrain-77")
    site = FakeSite(options=[(own, "BAHRAIN GRAND PRIX")],
                    pages={own: [("bh.pdf", CM_TITLE, "01.02.26 09:00")]})
    res = _run(site, "Bahrain Grand Prix (Malaysia)")
    assert res["found"] is True
    assert res["selected"]["href"].endswith("bh.pdf")



def test_ac7_no_candidate_page_returns_not_found_with_reason(calendar):
    calendar(SPA_CAL)
    site = FakeSite(
        options=[(_opt("British%20Grand%20Prix"), "British Grand Prix"),
                 (_opt("Hungarian%20Grand%20Prix"), "Hungarian Grand Prix")],
        pages={_opt("British%20Grand%20Prix"): [("b.pdf", CM_TITLE, "10.07.26 09:00")],
               _opt("Hungarian%20Grand%20Prix"): [("h.pdf", CM_TITLE, "10.07.26 09:00")]})
    res = _run(site, "Belgian Grand Prix")
    assert res["found"] is False
    assert isinstance(res["reason"], str) and res["reason"]


def test_ac7_candidate_page_with_no_documents_in_window_returns_not_found(calendar):
    calendar(SPA_CAL)
    res = _run(_spa_site(ardennes_rows=[]), "Belgian Grand Prix")
    assert res["found"] is False
    assert isinstance(res["reason"], str) and res["reason"]


def test_ac7_window_documents_without_circuit_map_returns_not_found(calendar):
    calendar(SPA_CAL)
    site = _spa_site(ardennes_rows=[("steward.pdf", OTHER_TITLE, "15.07.26 12:00")])
    res = _run(site, "Belgian Grand Prix")
    assert res["found"] is False
    assert isinstance(res["reason"], str) and res["reason"]



def test_ac8_season_page_without_event_list_uses_constructed_url(calendar):
    calendar(SPA_CAL)
    constructed = EVENT_PREFIX + quote("Belgian Grand Prix")
    site = FakeSite(options=[], season_html="<html><body><p>layout changed</p></body></html>",
                    pages={constructed: [("cm.pdf", CM_TITLE, "01.03.26 09:00")]})
    res = _run(site, "Belgian Grand Prix")
    assert res["found"] is True
    assert res["selected"]["href"].endswith("cm.pdf")
    assert BASE + constructed in site.requests


def test_ac8_unparseable_season_page_uses_constructed_url_without_raising(calendar):
    calendar(SPA_CAL)
    constructed = EVENT_PREFIX + quote("Belgian Grand Prix")
    site = FakeSite(options=[], season_html="<<<not html <select><option value=",
                    pages={constructed: [("cm.pdf", CM_TITLE, "01.03.26 09:00")]})
    res = _run(site, "Belgian Grand Prix")
    assert res["found"] is True
    assert BASE + constructed in site.requests



def test_candidate_page_that_fails_to_fetch_is_skipped_and_next_page_is_used(calendar):
    calendar(SPA_CAL)
    site = FakeSite(
        options=[(_opt("Broken%20Grand%20Prix"), "Broken Grand Prix"),
                 (_opt("Ardennes%20Grand%20Prix"), "Ardennes Grand Prix")],
        pages={_opt("Ardennes%20Grand%20Prix"): [
            ("ardennes_cm.pdf", CM_TITLE, "14.07.26 09:00")]})
    res = _run(site, "Belgian Grand Prix")
    assert BASE + _opt("Broken%20Grand%20Prix") in site.requests
    assert res["found"] is True
    assert res["selected"]["href"].endswith("ardennes_cm.pdf")
    assert [c["href"].rsplit("/", 1)[1] for c in res["candidates"]] == ["ardennes_cm.pdf"]


def test_all_candidate_pages_failing_to_fetch_returns_not_found_without_raising(calendar):
    calendar(SPA_CAL)
    site = FakeSite(
        options=[(_opt("Broken%20Grand%20Prix"), "Broken Grand Prix"),
                 (_opt("Also%20Broken%20Grand%20Prix"), "Also Broken Grand Prix")],
        pages={})
    res = _run(site, "Belgian Grand Prix")
    assert BASE + _opt("Broken%20Grand%20Prix") in site.requests
    assert BASE + _opt("Also%20Broken%20Grand%20Prix") in site.requests
    assert res["found"] is False
    assert isinstance(res["reason"], str) and res["reason"]


def test_ac8_season_page_fetch_failure_uses_constructed_url_without_raising(calendar):
    calendar(SPA_CAL)
    constructed = EVENT_PREFIX + quote("Belgian Grand Prix")
    site = FakeSite(options=[],
                    pages={constructed: [("cm.pdf", CM_TITLE, "01.03.26 09:00")]})
    del site.pages[SEASON_URL]
    res = _run(site, "Belgian Grand Prix")
    assert SEASON_URL in site.requests
    assert res["found"] is True
    assert res["selected"]["href"].endswith("cm.pdf")
    assert BASE + constructed in site.requests
