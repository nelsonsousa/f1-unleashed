import json
import logging
import time
from datetime import date, timedelta

from tests._824_support import (
    CAP_BYTES, COOKIE_VALUE, FULL_UA, SECRET_QUERY, SETTLE_SECONDS, URL, clock, client, day_file, home, post, uid,
    valid_record,
)

MB = 1024 * 1024
FORBIDDEN_KEYS = {"sessionid", "session", "sessionname", "event", "eventkey", "cachekey", "ip", "remote", "useragent",
                  "cookie", "referer", "referrer", "host", "url", "query"}


def wait_until(predicate, seconds=3.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def metrics_total_bytes(directory):
    total = 0
    for f in directory.glob("client-*.jsonl"):
        try:
            total += f.stat().st_size
        except FileNotFoundError:
            pass
    return total


def all_keys(node, out=None):
    out = set() if out is None else out
    if isinstance(node, dict):
        for k, v in node.items():
            out.add(k.lower())
            all_keys(v, out)
    elif isinstance(node, list):
        for v in node:
            all_keys(v, out)
    return out


def test_records_go_to_a_daily_file_under_metrics_in_the_data_home(client, home):
    assert post(client, valid_record(pageId=uid())).status_code == 204
    home.wait_for(1)
    files = home.files()
    assert len(files) == 1
    assert files[0].parent == home.metrics_dir()
    today = date.today()
    allowed = {f"client-{(today + timedelta(days=d)).isoformat()}.jsonl" for d in (-1, 0, 1)}
    assert files[0].name in allowed, files[0].name


def test_two_records_are_two_lines_of_one_file_each_a_json_object(client, home):
    for _ in range(2):
        assert post(client, valid_record(pageId=uid())).status_code == 204
    home.wait_for(2)
    files = home.files()
    assert len(files) == 1
    raw = files[0].read_text()
    assert raw.endswith("\n")
    lines = raw.splitlines()
    assert len(lines) == 2
    for ln in lines:
        assert isinstance(json.loads(ln), dict)
        assert "\n" not in ln


def test_a_new_day_file_is_not_touched_by_older_files_and_older_files_are_not_rewritten(client, home):
    old = day_file(home.root, 3)
    before = old.read_bytes()
    assert post(client, valid_record(pageId=uid())).status_code == 204
    home.wait_for(2)
    assert old.read_bytes() == before


def test_retention_keeps_the_newest_fourteen_daily_files(client, home):
    for d in range(1, 21):
        day_file(home.root, d)
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert wait_until(lambda: len(home.files()) <= 14)
    names = [f.name for f in home.files()]
    assert len(names) == 14, names
    today = date.today()
    for d in range(14, 21):
        assert f"client-{(today - timedelta(days=d)).isoformat()}.jsonl" not in names, d
    for d in range(1, 12):
        assert f"client-{(today - timedelta(days=d)).isoformat()}.jsonl" in names, d


def test_retention_leaves_files_that_are_not_metrics_day_files_alone(client, home):
    home.metrics_dir().mkdir(parents=True)
    other = home.metrics_dir() / "README.txt"
    other.write_text("keep me")
    for d in range(1, 21):
        day_file(home.root, d)
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert wait_until(lambda: len(home.files()) <= 14)
    assert other.read_text() == "keep me"


def test_size_cap_deletes_the_oldest_files_first_and_keeps_today(client, home):
    oldest = day_file(home.root, 3, size=20 * MB)
    middle = day_file(home.root, 2, size=20 * MB)
    newest = day_file(home.root, 1, size=20 * MB)
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert wait_until(lambda: not oldest.exists())
    total = metrics_total_bytes(home.metrics_dir())
    assert total <= CAP_BYTES, total
    assert middle.exists() and newest.exists()
    assert any(f.name not in (oldest.name, middle.name, newest.name) for f in home.files())


def test_size_cap_deletes_more_than_one_file_when_needed(client, home):
    files = [day_file(home.root, d, size=30 * MB) for d in (4, 3, 2, 1)]
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert wait_until(lambda: metrics_total_bytes(home.metrics_dir()) <= CAP_BYTES)
    assert not files[0].exists()
    assert files[3].exists()


def test_stored_line_carries_no_ip_user_agent_cookie_query_or_session_name(client, home):
    headers = {
        "user-agent": FULL_UA,
        "cookie": f"track={COOKIE_VALUE}",
        "referer": f"http://testserver/race?{SECRET_QUERY}",
        "x-forwarded-for": "203.0.113.9",
        "origin": "http://testserver",
    }
    r = post(client, valid_record(pageId=uid()), headers=headers)
    assert r.status_code == 204, r.text
    line = home.wait_for(1)[0]
    for bad in (FULL_UA, "Mozilla", "AppleWebKit", COOKIE_VALUE, "203.0.113.9", "testclient", "127.0.0.1",
                "Monza", "session=", "event=", "2026-09-06", "Race?"):
        assert bad not in line, bad
    rec = json.loads(line)
    assert FORBIDDEN_KEYS.isdisjoint(all_keys(rec)), all_keys(rec) & FORBIDDEN_KEYS
    assert set(rec["ua"]) == {"family", "major"}
    assert "?" not in rec["page"]


def test_stored_line_has_no_session_identifier_only_the_coarse_session_type(client, home):
    r = post(client, valid_record(pageId=uid(), sessionType="qualifying"))
    assert r.status_code == 204
    rec = json.loads(home.wait_for(1)[0])
    assert rec["sessionType"] in ("practice", "qualifying", "race")
    assert "sessionid" not in all_keys(rec)


def test_a_write_failure_is_logged_once_a_minute_and_never_reaches_the_request(client, home, clock, caplog):
    home.metrics_dir().write_text("this is a file where the directory should be")
    with caplog.at_level(logging.WARNING):
        codes = [post(client, valid_record(pageId=uid())).status_code for _ in range(3)]
        time.sleep(SETTLE_SECONDS)
        first = [r for r in caplog.records if "metric" in r.getMessage().lower() and r.levelno >= logging.WARNING]
        assert all(c < 500 for c in codes), codes
        assert len(first) == 1, [r.getMessage() for r in first]
        clock.advance(61)
        post(client, valid_record(pageId=uid()))
        time.sleep(SETTLE_SECONDS)
        second = [r for r in caplog.records if "metric" in r.getMessage().lower() and r.levelno >= logging.WARNING]
        assert len(second) == 2
    assert client.get("/api/v1/settings").status_code == 200


def test_a_write_failure_is_not_a_server_error_for_the_next_valid_request_after_recovery(client, home):
    home.metrics_dir().write_text("blocker")
    assert post(client, valid_record(pageId=uid())).status_code < 500
    home.metrics_dir().unlink()
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert len(home.wait_for(1)) >= 1


def test_hard_cap_drops_the_record_when_todays_file_alone_is_at_the_cap(client, home, caplog):
    from datetime import datetime, timezone
    from app.services import client_metrics
    name = client_metrics.day_file_name(datetime.now(timezone.utc))
    path = home.metrics_dir() / name
    home.metrics_dir().mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(CAP_BYTES)
    dropped_before = client_metrics.writer.dropped
    with caplog.at_level(logging.WARNING):
        codes = [post(client, valid_record(pageId=uid())).status_code for _ in range(3)]
        assert wait_until(lambda: client_metrics.writer.dropped - dropped_before == 3)
        time.sleep(SETTLE_SECONDS)
    assert codes == [204, 204, 204]
    assert path.stat().st_size == CAP_BYTES
    warnings = [r for r in caplog.records if "cap" in r.getMessage().lower() and r.levelno >= logging.WARNING]
    assert len(warnings) == 1, [r.getMessage() for r in warnings]


def test_records_are_written_again_once_the_total_is_back_under_the_cap(client, home):
    from datetime import datetime, timezone
    from app.services import client_metrics
    name = client_metrics.day_file_name(datetime.now(timezone.utc))
    path = home.metrics_dir() / name
    home.metrics_dir().mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        fh.truncate(CAP_BYTES)
    assert post(client, valid_record(pageId=uid())).status_code == 204
    time.sleep(SETTLE_SECONDS)
    assert path.stat().st_size == CAP_BYTES
    path.write_text("")
    assert post(client, valid_record(pageId=uid())).status_code == 204
    assert wait_until(lambda: path.stat().st_size > 0)
