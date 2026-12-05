"""1086 followup coverage signalr."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from signalrcore.messages.completion_message import CompletionMessage

from app.services import signalr_client as signalr_mod
from app.services.signalr_client import F1SignalRClient, _holds_capture_data
from tests.test_1086_signalr_archive_status import SESSION_INFO, Base, FakeHub, feed


class ScriptedHub(FakeHub):
    """Scripted hub."""

    def __init__(self, archive, client, replies=None):
        super().__init__(archive, client)
        self.replies = replies or {}

    def send(self, method, args, on_invocation=None):
        topics = list(args[0])
        self.sent.append((method, topics))
        if method != "Subscribe" or on_invocation is None:
            return
        key = next((t for t in topics if t in self.replies), None)
        if key is not None and isinstance(self.replies[key], Exception):
            on_invocation(CompletionMessage("1", None, str(self.replies[key])))
            return
        if key is not None and self.replies[key] == "never":
            return
        result = {}
        for t in topics:
            if t in self.replies:
                result[t] = self.replies[t]
            elif t == "ArchiveStatus":
                result[t] = {"Status": self.archive}
            elif t == "SessionInfo":
                result[t] = dict(SESSION_INFO)
            else:
                result[t] = {"snap": t}
        on_invocation(CompletionMessage("1", result, None))


class ScriptedBase(Base):
    def serve_scripted(self, client, replies, archive="Generating"):
        hub = ScriptedHub(archive, client, replies)
        client._get_auth_token = lambda: None
        builder = mock.MagicMock()
        builder.with_url.return_value = builder
        builder.configure_logging.return_value = builder
        builder.build.return_value = hub.connection
        with mock.patch.object(signalr_mod, "HubConnectionBuilder", return_value=builder), \
                mock.patch.object(signalr_mod.requests, "options", side_effect=Exception("no network")), \
                mock.patch.object(signalr_mod.time, "sleep", hub.sleep):
            client._is_running = True
            outcome = client._connect_and_serve()
        return hub, outcome

    def probe(self, keep_alive=False):
        return F1SignalRClient(cache_path=None, timeout=0, keep_alive=keep_alive)

    def recorder(self):
        return F1SignalRClient(cache_path=Path(self.tmp.name), timeout=0, is_race=True)


class ArchiveStatusAsJsonString(ScriptedBase):
    def test_reply_with_archive_status_as_json_string_complete(self):
        client = self.probe()
        self.serve_scripted(client, {"ArchiveStatus": json.dumps({"Status": "Complete"})})
        self.assertEqual(client.archive_status, "Complete")
        self.assertFalse(client.session_live)

    def test_reply_with_archive_status_as_json_string_generating(self):
        client = self.probe()
        self.serve_scripted(client, {"ArchiveStatus": json.dumps({"Status": "Generating"})})
        self.assertEqual(client.archive_status, "Generating")
        self.assertTrue(client.session_live)

    def test_feed_with_archive_status_as_json_string(self):
        client = self.probe(keep_alive=True)
        client._on_feed(["ArchiveStatus", json.dumps({"Status": "Generating"}), "2031-03-14T14:00:00Z"])
        self.assertEqual(client.archive_status, "Generating")

    def test_feed_with_unparsable_archive_status_string_is_ignored(self):
        client = self.probe(keep_alive=True)
        feed(client, "Complete")
        client._on_feed(["ArchiveStatus", "{not json", "2031-03-14T14:00:00Z"])
        self.assertEqual(client.archive_status, "Complete")

    def test_feed_with_an_unknown_status_value_is_ignored(self):
        client = self.probe(keep_alive=True)
        feed(client, "Generating")
        feed(client, "Starting")
        self.assertEqual(client.archive_status, "Generating")


class ReplyNotUnderstoodOrFailing(ScriptedBase):
    def test_archive_status_reply_not_understood_drops_the_connection_without_a_status(self):
        client = self.probe()
        hub, outcome = self.serve_scripted(client, {"ArchiveStatus": {"Status": "Whatever"}})
        self.assertEqual(outcome, "dropped")
        self.assertIsNone(client.archive_status)
        self.assertEqual(hub.subscribe_calls, [["ArchiveStatus"]])

    def test_archive_status_reply_missing_drops_the_connection(self):
        client = self.probe()
        _, outcome = self.serve_scripted(client, {"ArchiveStatus": None})
        self.assertEqual(outcome, "dropped")
        self.assertIsNone(client.archive_status)

    def test_archive_status_reply_error_drops_the_connection(self):
        client = self.probe()
        _, outcome = self.serve_scripted(client, {"ArchiveStatus": RuntimeError("hub said no")})
        self.assertEqual(outcome, "dropped")
        self.assertIsNone(client.archive_status)

    def test_other_topics_reply_error_drops_the_connection(self):
        client = self.recorder()
        _, outcome = self.serve_scripted(client, {"TimingData": RuntimeError("no timing")})
        self.assertEqual(outcome, "dropped")

    def test_no_reply_within_the_wait_drops_the_connection(self):
        client = self.probe()
        with mock.patch.object(signalr_mod, "STEP_REPLY_WAIT_S", -1):
            _, outcome = self.serve_scripted(client, {"ArchiveStatus": "never"})
        self.assertEqual(outcome, "dropped")
        self.assertIsNone(client.archive_status)


class LiveTopicList(unittest.TestCase):
    def test_heartbeat_is_in_the_topic_list_once(self):
        topics = signalr_mod._live_subscribe_topics()
        self.assertEqual(topics.count("Heartbeat"), 1)
        self.assertEqual(len(topics), len(set(topics)))

    def test_catalog_topics_missing_from_the_order_are_appended(self):
        with mock.patch.object(signalr_mod, "get_topics_for_session", return_value=["TimingData", "NewTopic"]):
            topics = signalr_mod._live_subscribe_topics()
        self.assertEqual(topics, signalr_mod.LIVE_TOPIC_ORDER + ["NewTopic"])


class HoldsCaptureData(unittest.TestCase):
    """Holds capture data."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "live.jsonl"

    def write(self, *lines):
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_missing_file_is_not_data(self):
        self.assertFalse(_holds_capture_data(self.path))

    def test_unreadable_path_is_not_data(self):
        self.assertFalse(_holds_capture_data(Path(self.tmp.name)))

    def test_empty_file_is_not_data(self):
        self.path.write_text("")
        self.assertFalse(_holds_capture_data(self.path))

    def test_blank_lines_only_are_not_data(self):
        self.write("", "   ", "")
        self.assertFalse(_holds_capture_data(self.path))

    def test_session_end_marker_only_is_a_dud(self):
        self.write(json.dumps({"Type": "_SessionEnd", "Json": {"MessageCount": 0}}))
        self.assertFalse(_holds_capture_data(self.path))

    def test_a_timing_record_is_data(self):
        self.write(json.dumps({"Type": "TimingData", "Json": {}}))
        self.assertTrue(_holds_capture_data(self.path))

    def test_data_followed_by_an_end_marker_is_data(self):
        self.write(json.dumps({"Type": "TimingData", "Json": {}}),
                   json.dumps({"Type": "_SessionEnd", "Json": {}}))
        self.assertTrue(_holds_capture_data(self.path))

    def test_a_corrupt_line_counts_as_data_so_it_is_never_truncated(self):
        self.write("{this is not json")
        self.assertTrue(_holds_capture_data(self.path))

    def test_a_corrupt_line_after_an_end_marker_still_counts_as_data(self):
        self.write(json.dumps({"Type": "_SessionEnd", "Json": {}}), "{broken")
        self.assertTrue(_holds_capture_data(self.path))

    def test_a_json_line_that_is_not_an_object_counts_as_data(self):
        self.write("[1, 2, 3]")
        self.assertTrue(_holds_capture_data(self.path))

    def test_a_directory_in_place_of_the_file_does_not_raise(self):
        self.path.mkdir()
        self.assertFalse(_holds_capture_data(self.path))


class LiveFileOpenedByTheClient(ScriptedBase):
    def run_client(self, folder):
        client = F1SignalRClient(cache_path=folder, timeout=0)
        client._is_running = True
        client._connect_and_serve = lambda: "stopped"
        client._run_connection()
        return client

    def test_existing_data_is_appended_to_not_truncated(self):
        folder = Path(self.tmp.name)
        record = json.dumps({"Type": "TimingData", "Json": {"a": 1}})
        (folder / "live.jsonl").write_text(record + "\n")
        self.run_client(folder)
        lines = (folder / "live.jsonl").read_text().splitlines()
        self.assertEqual(lines[0], record)
        self.assertEqual(json.loads(lines[-1])["Type"], "_SessionEnd")

    def test_a_corrupt_only_file_is_kept_and_appended_to(self):
        folder = Path(self.tmp.name)
        (folder / "live.jsonl").write_text("{broken\n")
        self.run_client(folder)
        lines = (folder / "live.jsonl").read_text().splitlines()
        self.assertEqual(lines[0], "{broken")

    def test_a_dud_file_is_truncated(self):
        folder = Path(self.tmp.name)
        (folder / "live.jsonl").write_text(json.dumps({"Type": "_SessionEnd", "Json": {}}) + "\n" * 1)
        self.run_client(folder)
        lines = (folder / "live.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["Type"], "_SessionEnd")


if __name__ == "__main__":
    unittest.main()
