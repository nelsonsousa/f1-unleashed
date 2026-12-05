"""1086 followup connection status."""

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app
from app.services import session_poller as sp

URL = "/api/v1/schedule/connection-status"


class ConnectionStatusEndpoint(unittest.TestCase):
    def setUp(self):
        self.addCleanup(sp.listener.__setitem__, 0, sp.listener[0])
        sp.listener[0] = None

    def state(self, connected=False, session_live=False):
        p = mock.patch.object(sp.live_capture, "signalr_state",
                              return_value={"connected": connected, "session_live": session_live})
        p.start()
        self.addCleanup(p.stop)

    def listener(self, status, connected=True, alive=True):
        sp.listener[0] = mock.Mock(archive_status=status, is_connected=connected, is_alive=alive,
                                   session_info=None)

    def get(self):
        response = TestClient(app).get(URL)
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_f2_status_is_null_when_nothing_listens_and_nothing_is_live(self):
        self.state()
        self.assertEqual(self.get(), {"status": None})

    def test_f2_status_is_null_when_the_listener_is_down(self):
        self.state()
        self.listener("Complete", connected=False)
        self.assertEqual(self.get(), {"status": None})

    def test_f2_status_is_awaiting_when_the_listener_is_connected_on_complete(self):
        self.state()
        self.listener("Complete")
        self.assertEqual(self.get(), {"status": "Connected (awaiting session start)"})

    def test_f2_status_is_awaiting_when_the_data_client_is_connected_without_a_live_session(self):
        self.state(connected=True)
        self.assertEqual(self.get(), {"status": "Connected (awaiting session start)"})

    def test_f2_status_is_live_when_a_session_is_live(self):
        self.state(connected=True, session_live=True)
        self.assertEqual(self.get(), {"status": "LIVE"})

    def test_f2_status_is_live_when_the_listener_sees_generating(self):
        self.state()
        self.listener("Generating")
        self.assertEqual(self.get(), {"status": "LIVE"})


if __name__ == "__main__":
    unittest.main()
