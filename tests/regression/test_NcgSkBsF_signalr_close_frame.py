import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from signalrcore.hub_connection_builder import HubConnectionBuilder
from signalrcore.transport.websockets.connection import ConnectionState

import app.services.signalr_client as signalr_mod
from app.services.signalr_client import F1SignalRClient


class _FakeWs:
    def __init__(self):
        self.sent = []

    def send(self, data, opcode=None):
        self.sent.append(data)

    def close(self):
        pass


class _Builder:
    hub = None

    def __init__(self):
        self._real = HubConnectionBuilder()

    def with_url(self, url, options=None):
        self._real.with_url(url, options={"skip_negotiation": True})
        return self

    def configure_logging(self, *a, **k):
        self._real.configure_logging(*a, **k)
        return self

    def build(self):
        hub = self._real.build()
        transport = hub.transport

        def start():
            transport._ws = _FakeWs()
            transport.state = ConnectionState.connected
            transport.handshake_received = True
            transport._on_open()

        hub.start = start
        hub.send = lambda *a, **k: None
        _Builder.hub = hub
        return hub


class GracefulCloseFrameEndsServeLoop(unittest.TestCase):

    def test_close_frame_makes_serve_loop_return_promptly(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        client = F1SignalRClient(cache_path=Path(tmp.name), timeout=0)
        client._is_running = True
        result = {}

        def serve():
            result["reason"] = client._connect_and_serve()

        with mock.patch.object(signalr_mod, "HubConnectionBuilder", _Builder), \
                mock.patch.object(signalr_mod.requests, "options", side_effect=RuntimeError("no net")), \
                mock.patch.object(client, "_get_auth_token", return_value=None):
            t = threading.Thread(target=serve, daemon=True)
            t.start()
            deadline = time.time() + 5
            while not client._is_connected and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(client._is_connected)
            _Builder.hub.transport.on_message(None, '{"type":7}\x1e')
            t.join(timeout=4)
            alive = t.is_alive()
            client._is_running = False
            t.join(timeout=3)
        self.assertFalse(alive, "serve loop still running 4s after a Close frame")
        self.assertEqual(result["reason"], "dropped")


if __name__ == "__main__":
    unittest.main()
