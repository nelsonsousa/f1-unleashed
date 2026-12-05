import asyncio
import logging
import threading
from pathlib import Path
from unittest import mock

import pytest

from app import main, notifications, parse_alerts, settings
from app.processing.message_bus import SessionMessageBus
from app.processing.processors import track_data_processor as tdp
from app.services import document_service
from app.services.track_map_validator import ValidationResult
from app.services.trackmap_pure import build_track_map as pure
from app.trackmap_core import build
from app.trackmap_core.fetch import DownloadError

URL = "https://www.fia.com/system/files/decision-document/x.pdf"


def join_senders():
    for thread in threading.enumerate():
        if thread.name == "pdf-parse-alert":
            thread.join(5)


@pytest.fixture
def sent():
    out = []
    parse_alerts._sent.clear()

    def fake(title, message, priority="default", tags=""):
        out.append(message)
        return True

    with mock.patch.object(notifications, "send_notification", fake):
        yield out
        join_senders()
    parse_alerts._sent.clear()


def errors(caplog):
    return [r.getMessage() for r in caplog.records
            if r.levelno == logging.ERROR and r.getMessage().startswith("PDF parse failure")]


def test_a_failure_is_logged_every_time_and_sent_once(sent, caplog):
    parse_alerts.report("s", "took 12 ms", event="E", document="d.pdf").join(5)
    assert parse_alerts.report("s", "took 99 ms", event="E", document="d.pdf") is None
    assert len(errors(caplog)) == 2
    assert sent == ["event: E\ndocument: d.pdf\nstage: s\nreason: took 12 ms"]
    parse_alerts.report("s", "took 12 ms", event="E", document="other.pdf").join(5)
    assert len(sent) == 2


@pytest.mark.parametrize("outcome", [{"return_value": False}, {"side_effect": RuntimeError("down")}])
def test_a_failed_notification_does_not_raise_and_is_tried_again(outcome, caplog):
    parse_alerts._sent.clear()
    with mock.patch.object(notifications, "send_notification", **outcome) as send:
        for _ in range(2):
            parse_alerts.report("s", "r", event="E", document="d").join(5)
    assert send.call_count == 2
    assert len(errors(caplog)) == 2
    parse_alerts._sent.clear()


def test_without_a_webhook_there_is_only_the_log_line(caplog):
    parse_alerts._sent.clear()
    with mock.patch.object(settings, "get", return_value=""), mock.patch("requests.post") as post:
        parse_alerts.report("s", "r", event="E", document="d").join(5)
    post.assert_not_called()
    assert len(errors(caplog)) == 1


def test_a_stage_error_in_the_map_build_names_event_document_and_stage(sent, caplog, tmp_path):
    def extract_legend(state):
        raise ValueError("extractLegend: not found")

    with mock.patch.object(pure, "extract_full_circuit_map_page"), \
         mock.patch.object(pure, "initial_state", return_value={}), \
         mock.patch.object(pure, "STAGES", (extract_legend,)), \
         pytest.raises(RuntimeError) as raised:
        main._build_track_map_sync(2026, "Qatar Grand Prix", str(tmp_path / "map.pdf"), 1, tmp_path)
    join_senders()
    assert raised.value.parse_reported
    expected = ("PDF parse failure: event=2026 Qatar Grand Prix document=map.pdf "
                "stage=extract_legend reason=ValueError: extractLegend: not found")
    assert errors(caplog) == [expected]
    assert len(sent) == 1


def test_a_reported_build_failure_is_not_notified_a_second_time():
    error = RuntimeError("bad pdf")
    error.parse_reported = True
    with mock.patch.object(main.document_service, "fetch_event_document",
                           return_value={"local_path": "x.pdf", "track_map_page": 1}), \
         mock.patch.object(main.event_key_service, "resolve_event", return_value=None), \
         mock.patch.object(main, "_build_track_map_for_event", new=mock.AsyncMock(side_effect=error)), \
         mock.patch.object(main.document_service, "record_document"), \
         mock.patch.object(main, "_notify_live", new=mock.AsyncMock()) as notify, \
         pytest.raises(RuntimeError):
        asyncio.run(main._run_track_map_build(2026, "E"))
    assert [c.args[0] for c in notify.call_args_list] == ["F1 Live: circuit map found"]


def test_a_missing_north_heading_is_reported(sent, caplog):
    with mock.patch.object(pure.page_extractor, "read_page"), \
         mock.patch.object(pure.page_extractor, "extract_north_heading",
                           return_value={"status": "not identified", "reason": "no arrow"}):
        assert pure.read_north_heading("/x/map.pdf", 1) is None
    join_senders()
    assert "document=map.pdf stage=north_heading" in errors(caplog)[0]
    assert len(sent) == 1


@pytest.mark.parametrize("stage,download,validate,raises", [
    ("download", {"side_effect": RuntimeError("curl failed")}, {}, RuntimeError),
    ("validate", {}, {"side_effect": KeyError("/Root")}, KeyError),
    ("validate", {}, {"return_value": ValidationResult(ok=False, reason="no_page")}, None),
])
def test_circuit_document_failures_are_reported(sent, caplog, stage, download, validate, raises):
    found = {"found": True, "candidates": [{"title": "Circuit Map", "href": URL}]}
    with mock.patch.object(document_service, "find_circuit_map_documents", return_value=found), \
         mock.patch.object(document_service, "_reusable_download", return_value=None), \
         mock.patch.object(document_service, "_record_rejection"), \
         mock.patch.object(document_service, "_fetch_binary", **download), \
         mock.patch.object(document_service, "_validate_document", **validate):
        if raises:
            with pytest.raises(raises):
                document_service.fetch_event_document(2026, "E")
        else:
            assert document_service.fetch_event_document(2026, "E") is None
    join_senders()
    assert f"event=2026 E document={URL} stage={stage}" in errors(caplog)[0]
    assert len(sent) == 1


def build_from_ds(tmp_path: Path, live: bool = False):
    processor = tdp.TrackDataProcessor(SessionMessageBus(), "Race", tmp_path / "2026" / "qatar" / "race")
    processor._live = live
    with mock.patch.object(processor, "_tell_clients", new=mock.AsyncMock()), \
         mock.patch.object(tdp, "RETRY_DELAYS_S", (0, 0)):
        processor._received = dict(zip(tdp.TOPICS, [{"url": URL, "sha256": "0" * 64}, {}, {}]))
        asyncio.run(processor._build(*processor._latest()))
    join_senders()


@pytest.mark.parametrize("stage,error", [
    ("validate_track_data", ValueError("bad data")),
    ("download", RuntimeError("differs from the one the DS built from")),
    ("build", ValueError("outside the page")),
])
def test_track_data_build_failures_are_reported(sent, caplog, tmp_path, stage, error):
    def failing(name):
        return {"side_effect": error} if name == stage else {}

    with mock.patch.object(build, "validate_track_data", **failing("validate_track_data")), \
         mock.patch.object(tdp, "fetch_document", **failing("download")), \
         mock.patch.object(build, "build_from_track_data", **failing("build")):
        build_from_ds(tmp_path)
    assert f"event=2026 qatar document={URL} stage={stage}" in errors(caplog)[0]
    assert len(errors(caplog)) == len(sent) == 1


def test_live_download_retries_log_each_try_and_send_once(sent, caplog, tmp_path):
    with mock.patch.object(build, "validate_track_data"), \
         mock.patch.object(tdp, "fetch_document", side_effect=DownloadError("curl timed out")):
        build_from_ds(tmp_path, live=True)
    assert len(errors(caplog)) == 3
    assert len(sent) == 1


def test_icon_match_failure_is_reported(sent, caplog):
    from app.services.trackmap.checkered_flag_matcher import _notify_failure
    _notify_failure("qatar", "no candidate")
    join_senders()
    assert "stage=legend_icon_match" in errors(caplog)[0]
    assert len(sent) == 1


def test_each_build_timeout_keeps_its_live_message_and_the_parse_failure_is_sent_once(sent, caplog):
    async def hang(year, event_name):
        await asyncio.Event().wait()

    async def three_timeouts():
        for _ in range(3):
            assert await main.get_or_start_track_map_build(2026, "E", "e") == "timeout"
            late = main._track_map_late_builds["2026|e"]
            late.cancel()
            await asyncio.gather(late, return_exceptions=True)

    with mock.patch.object(main, "_run_track_map_build", hang), \
         mock.patch.object(main, "_track_map_build_timeout_s", return_value=0.01), \
         mock.patch.object(main, "_record_track_map_attempt", new=mock.AsyncMock()), \
         mock.patch.object(main, "_emit_track_map_build_state", new=mock.AsyncMock()), \
         mock.patch.object(main, "_notify_live", new=mock.AsyncMock()) as notify, \
         mock.patch.dict(main._track_map_builds, clear=True), \
         mock.patch.dict(main._track_map_late_builds, clear=True), \
         mock.patch.dict(main._track_map_build_errors, clear=True), \
         mock.patch.dict(main._track_map_build_failed_at, clear=True):
        asyncio.run(three_timeouts())
    join_senders()
    assert [c.args for c in notify.call_args_list] == [
        ("F1 Live: track map error", "Track map generation for E timed out after 0.01 s.")] * 3
    assert len(errors(caplog)) == 3
    assert len(sent) == 1
