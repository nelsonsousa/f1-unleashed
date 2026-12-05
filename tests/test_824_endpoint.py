import ast
import importlib.util
import json
import logging
import sys

import pytest

from tests._824_support import (
    MAX_BODY, SECRET_QUERY, SETTLE_SECONDS, URL, clock, client, control, home, padded_body,
    post, record_without, refused, set_beacon, uid, valid_record,
)

import time


def test_valid_record_returns_204_with_an_empty_body_and_appends_exactly_one_line(client, home):
    r = post(client, valid_record(pageId=uid()))
    assert r.status_code == 204, r.text
    assert r.content == b""
    lines = home.wait_for(1)
    assert len(lines) == 1
    stored = json.loads(lines[0])
    assert stored["longTasks"] == {"count": 4, "totalMs": 740, "maxMs": 300, "over100": 3, "over250": 2}
    assert stored["frames"]["count"] == 3600
    assert stored["mode"] == "replay"


def test_record_without_the_optional_groups_is_accepted(client, home):
    r = post(client, record_without("longTasks", "inputDelay", "heapBytes", "seek"))
    assert r.status_code == 204, r.text
    assert len(home.wait_for(1)) == 1


def test_default_is_on_so_a_fresh_install_accepts_beacons_without_any_setting_change(client, home):
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert len(home.wait_for(1)) == 1


def test_host_not_in_the_allowlist_is_refused_with_400_and_writes_nothing(client, home):
    r = refused(client, home, 400, valid_record(pageId=uid()), headers={"host": "evil.example"})
    assert r.content != b""


def test_disallowed_origin_is_403_and_writes_nothing(client, home):
    refused(client, home, 403, valid_record(pageId=uid()), headers={"origin": "http://evil.example"})


def test_origin_with_a_path_or_scheme_trick_is_refused(client, home):
    refused(client, home, 403, valid_record(pageId=uid()), headers={"origin": "http://testserver/x"})
    refused(client, home, 403, valid_record(pageId=uid()), headers={"origin": "null"})


def test_allowlisted_origin_and_absent_origin_are_accepted(client, home):
    assert post(client, valid_record(pageId=uid()), headers={"origin": "http://testserver"}).status_code == 204
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert len(home.wait_for(2)) == 2


def test_content_type_other_than_json_is_415_and_writes_nothing(client, home):
    body = json.dumps(valid_record(pageId=uid()))
    refused(client, home, 415, raw=body, headers={"content-type": "text/plain"})
    refused(client, home, 415, raw=body, headers={"content-type": "application/x-www-form-urlencoded"})


def test_content_type_with_charset_parameter_is_accepted(client, home):
    r = post(client, valid_record(pageId=uid()), headers={"content-type": "application/json; charset=utf-8"})
    assert r.status_code == 204, r.text
    assert len(home.wait_for(1)) == 1


def test_body_of_exactly_the_limit_is_accepted_and_one_byte_over_is_413_by_content_length(client, home):
    ok = post(client, raw=padded_body(MAX_BODY))
    assert ok.status_code == 204, ok.text
    assert len(home.wait_for(1)) == 1
    before = home.lines()
    over = post(client, raw=padded_body(MAX_BODY + 1))
    assert over.status_code == 413
    time.sleep(SETTLE_SECONDS)
    assert home.lines() == before


def test_chunked_body_over_the_limit_without_content_length_is_413_and_writes_nothing(client, home):
    before = control(client, home)

    def chunks():
        yield padded_body(MAX_BODY)[: MAX_BODY // 2]
        yield b" " * (MAX_BODY // 2)
        yield b" " * 4096

    r = client.post(URL, content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413
    time.sleep(SETTLE_SECONDS)
    assert home.lines() == before


def test_very_large_body_is_413(client, home):
    refused(client, home, 413, raw=b"{" + b" " * 2_000_000 + b"}")


def _mut(**over):
    return valid_record(**{"pageId": uid(), **over})


BAD_BODIES = {
    "unknown top level field": lambda: _mut(extra="x"),
    "unknown nested field": lambda: _mut(longTasks={"count": 1, "totalMs": 1, "maxMs": 1, "over100": 0, "over250": 0, "attribution": "x"}),
    "session identifier field": lambda: _mut(sessionId="2026_2026-09-06_Monza_Race"),
    "ip field": lambda: _mut(ip="10.0.0.1"),
    "missing page id": lambda: record_without("pageId"),
    "missing version": lambda: record_without("v"),
    "missing frames": lambda: record_without("frames"),
    "missing breach": lambda: record_without("breach"),
    "mode outside the closed set": lambda: _mut(mode="fast"),
    "session type outside the closed set": lambda: _mut(sessionType="Race 2026 Monza"),
    "speed outside the buckets": lambda: _mut(speed="fast"),
    "text where a number belongs": lambda: _mut(windowMs="sixty seconds"),
    "text where a boolean belongs": lambda: _mut(breach="maybe"),
    "list where a number belongs": lambda: _mut(windowMs=[60000]),
    "null where an object belongs": lambda: _mut(frames=None),
    "wrong bucket count": lambda: _mut(frames={"count": 1, "maxMs": 1, "buckets": [1, 0, 0]}),
    "negative count": lambda: _mut(longTasks={"count": -1, "totalMs": 1, "maxMs": 1, "over100": 0, "over250": 0}),
    "negative duration": lambda: _mut(bus={"messages": 1, "maxHandlerMs": -5, "maxQueueAgeMs": 1, "buckets": [1, 0, 0, 0, 0]}),
    "ratio above one": lambda: _mut(hiddenRatio=1.5),
    "ratio below zero": lambda: _mut(restoringRatio=-0.1),
    "page id too long": lambda: _mut(pageId="p" * 200),
    "empty page id": lambda: _mut(pageId=""),
    "slowest list too long": lambda: _mut(flush={"count": 1, "maxMs": 1, "buckets": [1, 0, 0, 0, 0],
                                                 "slowest": [{"id": f"i{n}", "ms": 1} for n in range(40)]}),
    "render id too long": lambda: _mut(flush={"count": 1, "maxMs": 1, "buckets": [1, 0, 0, 0, 0],
                                              "slowest": [{"id": "x" * 500, "ms": 1}]}),
}
BAD_BODIES["unknown field in ua"] = lambda: _mut(ua={"family": "chrome", "major": 130, "full": "x"})


@pytest.mark.parametrize("name", sorted(BAD_BODIES))
def test_schema_violation_is_422_and_writes_nothing(client, home, name):
    refused(client, home, 422, BAD_BODIES[name]())


@pytest.mark.parametrize("raw", [b"", b"not json", b"[]", b"[1,2]", b"\"text\"", b"null", b"{\"v\":",
                                  b"{\"v\":1,\"windowMs\":NaN}", b"{\"v\":1,\"windowMs\":Infinity}"])
def test_non_object_or_malformed_json_is_rejected_and_writes_nothing(client, home, raw):
    before = control(client, home)
    r = post(client, raw=raw)
    assert r.status_code in (400, 422), r.status_code
    time.sleep(SETTLE_SECONDS)
    assert home.lines() == before


def test_non_finite_numbers_inside_an_otherwise_valid_record_are_rejected(client, home):
    before = control(client, home)
    for token in ("NaN", "Infinity", "-Infinity"):
        raw = json.dumps(valid_record(pageId=uid())).replace('"windowMs": 60000', f'"windowMs": {token}')
        assert token in raw
        r = post(client, raw=raw)
        assert r.status_code in (400, 422), (token, r.status_code)
    time.sleep(SETTLE_SECONDS)
    assert home.lines() == before


def _refused_or_bounded(client, home, body, getter, bound):
    before = control(client, home)
    r = post(client, body)
    time.sleep(SETTLE_SECONDS)
    after = home.lines()
    if r.status_code == 422:
        assert after == before
        return
    assert r.status_code == 204, r.status_code
    assert len(after) == len(before) + 1
    assert getter(json.loads(after[-1])) <= bound


def test_an_absurdly_large_number_is_refused_or_clamped_never_stored_as_sent(client, home):
    body = valid_record(pageId=uid(), windowMs=10 ** 15)
    _refused_or_bounded(client, home, body, lambda rec: rec["windowMs"], 24 * 3600 * 1000)


def test_an_absurdly_large_count_is_refused_or_clamped_never_stored_as_sent(client, home):
    body = valid_record(pageId=uid(), bus={"messages": 10 ** 15, "maxHandlerMs": 1, "maxQueueAgeMs": 1, "buckets": [1, 0, 0, 0, 0]})
    _refused_or_bounded(client, home, body, lambda rec: rec["bus"]["messages"], 10 ** 9)


def test_a_page_path_carrying_a_query_string_is_refused_or_stripped_never_stored(client, home):
    before = control(client, home)
    r = post(client, valid_record(pageId=uid(), page="/race?" + SECRET_QUERY))
    time.sleep(SETTLE_SECONDS)
    after = home.lines()
    if r.status_code == 422:
        assert after == before
    else:
        assert r.status_code == 204
        text = after[-1]
        assert "?" not in json.loads(text)["page"]
        assert "Monza" not in text and "session=" not in text


def test_a_page_path_with_a_fragment_or_a_full_url_is_refused_or_reduced_to_a_path(client, home):
    for page in ("http://evil.example/race", "/race#frag", "race"):
        before = home.lines()
        r = post(client, valid_record(pageId=uid(), page=page))
        time.sleep(SETTLE_SECONDS)
        after = home.lines()
        if r.status_code == 422:
            assert after == before, page
        else:
            assert r.status_code == 204, page
            stored = json.loads(after[-1])["page"]
            assert stored.startswith("/") and "#" not in stored and "//" not in stored, (page, stored)


def test_a_string_over_the_cap_is_refused_or_truncated_to_the_cap(client, home):
    before = control(client, home)
    body = valid_record(pageId=uid(), ua={"family": "c" * 300, "major": 130})
    r = post(client, body)
    time.sleep(SETTLE_SECONDS)
    after = home.lines()
    if r.status_code == 422:
        assert after == before
    else:
        assert r.status_code == 204
        assert len(json.loads(after[-1])["ua"]["family"]) <= 64


def test_kill_switch_false_answers_404_and_writes_nothing_then_true_accepts_again(client, home):
    before = control(client, home)
    set_beacon(client, False)
    for _ in range(3):
        r = post(client, valid_record(pageId=uid()))
        assert r.status_code == 404, r.status_code
    time.sleep(SETTLE_SECONDS)
    assert home.lines() == before
    stored = json.loads(home.store.file.read_text())
    assert stored["metrics"]["clientBeacon"] is False
    set_beacon(client, True)
    r = post(client, valid_record(pageId=uid()))
    assert r.status_code == 204, r.status_code
    assert len(home.wait_for(len(before) + 1)) == len(before) + 1


def test_kill_switch_false_is_404_even_for_a_malformed_body(client, home):
    control(client, home)
    set_beacon(client, False)
    assert post(client, raw=b"garbage").status_code == 404


def test_page_id_burst_allows_ten_and_the_eleventh_is_429_and_writes_nothing(client, home):
    pid = uid()
    codes = [post(client, valid_record(pageId=pid)).status_code for _ in range(11)]
    assert codes == [204] * 10 + [429]
    home.wait_for(10)
    time.sleep(SETTLE_SECONDS)
    assert len(home.lines()) == 10


def test_page_id_bucket_refills_after_a_minute(client, home, clock):
    pid = uid()
    codes = [post(client, valid_record(pageId=pid)).status_code for _ in range(11)]
    assert codes[-1] == 429
    clock.advance(61)
    assert post(client, valid_record(pageId=pid)).status_code == 204


def test_one_page_id_being_limited_does_not_limit_another(client, home):
    pid = uid()
    for _ in range(11):
        post(client, valid_record(pageId=pid))
    assert post(client, valid_record(pageId=uid())).status_code == 204


def test_global_cap_of_sixty_requests_a_minute_holds_across_page_ids(client, home):
    codes = [post(client, valid_record(pageId=uid())).status_code for _ in range(61)]
    assert codes[:60] == [204] * 60
    assert codes[60] == 429


def test_beacon_handler_does_not_import_the_processing_database_or_message_bus():
    from app.main import app
    routes = [r for r in app.routes if getattr(r, "path", None) == URL]
    assert routes, f"no route {URL}"
    seen = set()
    todo = [sys.modules[routes[0].endpoint.__module__]]
    forbidden = []
    while todo:
        mod = todo.pop()
        if mod.__name__ in seen:
            continue
        seen.add(mod.__name__)
        tree = ast.parse(open(mod.__file__, encoding="utf-8").read())
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = importlib.util.resolve_name("." * node.level + (node.module or ""), mod.__package__) if node.level else (node.module or "")
                names = [base] + [f"{base}.{a.name}" for a in node.names]
            for n in names:
                low = n.lower()
                if low.startswith("app.processing") or "message_bus" in low or "database" in low:
                    forbidden.append((mod.__name__, n))
                if "metric" in low and n in sys.modules and n not in seen:
                    todo.append(sys.modules[n])
    assert forbidden == []


def test_deeply_nested_json_is_422_not_500_and_logs_no_traceback(client, home, caplog):
    before = control(client, home)
    with caplog.at_level(logging.ERROR):
        r = post(client, raw=b"[" * 8000)
    assert r.status_code == 422, r.status_code
    time.sleep(SETTLE_SECONDS)
    assert home.lines() == before
    assert [rec for rec in caplog.records if rec.exc_info] == []


def test_the_422_detail_never_echoes_client_supplied_key_names(client, home):
    hostile = "evil\n<script>alert(1)</script>"
    r = refused(client, home, 422, _mut(**{hostile: 1}))
    assert "script" not in r.text
    assert "evil" not in r.text
    assert "\\n" not in r.json()["detail"]


def test_the_422_detail_is_fixed_text_for_a_nested_unknown_key(client, home):
    hostile = "k\n<script>"
    r = refused(client, home, 422, _mut(longTasks={"count": 1, "totalMs": 1, "maxMs": 1, "over100": 0, "over250": 0, hostile: 1}))
    assert "script" not in r.text
    assert r.json()["detail"] == "Invalid record"
