"""1086 signalr archive status."""

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from signalrcore.messages.completion_message import CompletionMessage

from app.services import signalr_client as signalr_mod
from app.services.signalr_client import F1SignalRClient

SESSION_INFO = {"Key": 13001, "Type": "Race", "Name": "Race", "StartDate": "2031-03-15T01:00:00",
                "EndDate": "2031-03-15T03:00:00", "GmtOffset": "11:00:00",
                "Meeting": {"Name": "Australian Grand Prix", "Location": "Melbourne"}}
TOPICS = ["SessionInfo", "Heartbeat", "ArchiveStatus", "DriverList", "TimingData", "SessionStatus"]
TICK_LIMIT = 40


class FakeHub:
    def __init__(self, archive, client):
        self.archive = archive
        self.client = client
        self.sent = []
        self.connection = mock.MagicMock()
        self.connection.start.side_effect = lambda: setattr(client, "_is_connected", True)
        self.connection.send.side_effect = self.send
        self.ticks = 0
        self.script = {}

    def send(self, method, args, on_invocation=None):
        topics = list(args[0])
        self.sent.append((method, topics))
        if method != "Subscribe" or on_invocation is None:
            return
        result = {}
        for t in topics:
            if t == "ArchiveStatus":
                result[t] = {"Status": self.archive}
            elif t == "SessionInfo":
                result[t] = dict(SESSION_INFO)
            else:
                result[t] = {"snap": t}
        on_invocation(CompletionMessage("1", result, None))

    def sleep(self, seconds):
        if seconds >= 1:
            self.ticks += 1
            action = self.script.get(self.ticks)
            if action:
                action()
            if self.ticks >= TICK_LIMIT:
                self.client._is_running = False

    @property
    def subscribed(self):
        return [t for method, topics in self.sent if method == "Subscribe" for t in topics]

    @property
    def subscribe_calls(self):
        return [topics for method, topics in self.sent if method == "Subscribe"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(signalr_mod, "_live_subscribe_topics", return_value=list(TOPICS))
        p.start()
        self.addCleanup(p.stop)

    def serve(self, client, archive, script=None):
        hub = FakeHub(archive, client)
        hub.script = script or {}
        client._get_auth_token = lambda: None
        builder = mock.MagicMock()
        builder.with_url.return_value = builder
        builder.configure_logging.return_value = builder
        builder.build.return_value = hub.connection
        with mock.patch.object(signalr_mod, "HubConnectionBuilder", return_value=builder), \
                mock.patch.object(signalr_mod.requests, "options", side_effect=Exception("no network in tests")), \
                mock.patch.object(signalr_mod.time, "sleep", hub.sleep):
            client._is_running = True
            outcome = client._connect_and_serve()
        return hub, outcome


def feed(client, status):
    client._on_feed(["ArchiveStatus", {"Status": status}, "2031-03-14T14:00:00.000Z"])


class ProbeConnection(Base):
    def make(self, keep_alive):
        return F1SignalRClient(cache_path=None, timeout=0, keep_alive=keep_alive)

    def test_r1_probe_subscribes_only_archive_status_when_complete(self):
        client = self.make(False)
        hub, _ = self.serve(client, "Complete")
        self.assertEqual(hub.subscribe_calls[0], ["ArchiveStatus"])
        self.assertEqual(set(hub.subscribed), {"ArchiveStatus"})

    def test_r41_ac5_keep_alive_false_disconnects_on_complete(self):
        client = self.make(False)
        hub, outcome = self.serve(client, "Complete")
        self.assertEqual(client.archive_status, "Complete")
        self.assertEqual(outcome, "stopped")
        self.assertLess(hub.ticks, TICK_LIMIT, "probe kept waiting after Complete")

    def test_ac1_probe_writes_nothing_to_disk(self):
        client = self.make(False)
        before = sorted(p.name for p in Path(self.tmp.name).rglob("*"))
        self.serve(client, "Complete")
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).rglob("*")), before)
        self.assertIsNone(getattr(client, "cache_path", None))

    def test_ac5_keep_alive_true_stays_connected_on_complete(self):
        client = self.make(True)
        hub, _ = self.serve(client, "Complete")
        self.assertEqual(client.archive_status, "Complete")
        self.assertGreaterEqual(hub.ticks, TICK_LIMIT, "keepAlive probe disconnected on Complete")
        self.assertEqual(set(hub.subscribed), {"ArchiveStatus"})

    def test_ac5_keep_alive_true_reports_the_flip_to_generating(self):
        client = self.make(True)
        hub, _ = self.serve(client, "Complete", script={5: lambda: feed(client, "Generating")})
        self.assertEqual(client.archive_status, "Generating")
        self.assertNotIn("TimingData", hub.subscribed, "the probe must not become the data connection")

    def test_d2_keep_alive_probe_reports_generating_then_complete(self):
        client = self.make(True)
        seen = []
        script = {5: lambda: (feed(client, "Generating"), seen.append(client.archive_status)),
                  9: lambda: (feed(client, "Complete"), seen.append(client.archive_status))}
        self.serve(client, "Complete", script=script)
        self.assertEqual(seen, ["Generating", "Complete"])

    def test_r12_probe_reports_generating_at_connect(self):
        client = self.make(False)
        hub, _ = self.serve(client, "Generating")
        self.assertEqual(client.archive_status, "Generating")
        self.assertNotIn("TimingData", hub.subscribed)


class RecordingConnection(Base):
    def make(self):
        return F1SignalRClient(cache_path=Path(self.tmp.name) / "2031" / "evt" / "Race", timeout=0, is_race=True)

    def test_r1_recording_client_subscribes_everything_in_one_call_in_order(self):
        client = self.make()
        hub, _ = self.serve(client, "Generating")
        self.assertEqual(hub.subscribe_calls, [signalr_mod._live_subscribe_topics()])


class LiveMarkerAndAppend(Base):
    def setUp(self):
        super().setUp()
        self.cache = Path(self.tmp.name) / "2031" / "evt" / "Race"
        self.cache.mkdir(parents=True)

    def run_client(self, serve_result="stopped", during=None):
        client = F1SignalRClient(cache_path=self.cache)
        client._is_running = True

        def fake_serve():
            if during:
                during(client)
            return serve_result

        client._connect_and_serve = fake_serve
        client._run_connection()
        return client

    def test_ac8_opening_the_recording_client_does_not_create_the_live_marker(self):
        self.run_client()
        self.assertFalse((self.cache / ".live").exists())

    def test_ac8_sessionstatus_ends_does_not_touch_the_marker(self):
        (self.cache / ".live").touch()

        def ends(client):
            client._process_message("SessionStatus", {"Status": "Ends"},
                                    datetime.now(timezone.utc).replace(tzinfo=None))

        self.run_client(during=ends)
        self.assertTrue((self.cache / ".live").exists(), "Ends removed .live; only ArchiveStatus Complete may")

    def test_d2_second_generating_appends_to_the_existing_capture(self):
        def write(client):
            client._process_message("CarData.z", {"provenance": "FIRST_RUN"},
                                    datetime.now(timezone.utc).replace(tzinfo=None))

        self.run_client(during=write)
        (self.cache / ".live").unlink(missing_ok=True)
        self.run_client()
        content = (self.cache / "live.jsonl").read_text()
        self.assertIn("FIRST_RUN", content, "a later Generating overwrote the existing capture")
        lines = [json.loads(l) for l in content.splitlines() if l.strip()]
        self.assertTrue(any(l.get("Type") == "CarData.z" for l in lines))


if __name__ == "__main__":
    unittest.main()
