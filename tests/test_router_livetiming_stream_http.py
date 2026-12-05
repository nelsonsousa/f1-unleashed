"""Router livetiming stream http."""
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app
import app.routers.livetiming_stream as stream_router


class FakeEngine:
    def __init__(self):
        self.commands = []
        self.client_id = 7

    async def add_client(self, ws, start_at_zero: bool = False):
        return self.client_id

    async def handle_command(self, cmd):
        self.commands.append(cmd)

    def remove_client(self, client_id):
        pass


class WebsocketSessionEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_connect_and_forward_command_to_engine(self):
        fake_engine = FakeEngine()
        with mock.patch.object(stream_router.session_manager, "get_or_create",
                                mock.AsyncMock(return_value=fake_engine)):
            with self.client.websocket_connect("/api/v1/livetiming/ws/2026_Spa_Race") as ws:
                ws.send_json({"cmd": "play"})
                ws.close()
        self.assertEqual(len(fake_engine.commands), 1)
        self.assertEqual(fake_engine.commands[0]["cmd"], "play")
        self.assertIn("_ws", fake_engine.commands[0])

    def test_non_object_command_is_ignored_not_fatal(self):
        fake_engine = FakeEngine()
        with mock.patch.object(stream_router.session_manager, "get_or_create",
                                mock.AsyncMock(return_value=fake_engine)):
            with self.client.websocket_connect("/api/v1/livetiming/ws/2026_Spa_Race") as ws:
                ws.send_text("[1, 2, 3]")
                ws.send_json({"cmd": "pause"})
                ws.close()
        self.assertEqual(len(fake_engine.commands), 1)
        self.assertEqual(fake_engine.commands[0]["cmd"], "pause")

    def test_unknown_session_sends_error_topic_and_closes(self):
        with mock.patch.object(stream_router.session_manager, "get_or_create",
                                mock.AsyncMock(side_effect=ValueError("Session not found: nope"))):
            with self.client.websocket_connect("/api/v1/livetiming/ws/nope") as ws:
                msg = ws.receive_json()
        self.assertEqual(msg["topic"], "error")
        self.assertIn("Session not found", msg["data"]["message"])


if __name__ == "__main__":
    unittest.main()
