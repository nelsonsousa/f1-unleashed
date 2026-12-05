import unittest
from unittest import mock

from app.processing.session import SessionEngine


def _engine() -> SessionEngine:
    return SessionEngine.__new__(SessionEngine)


class HandleCommandValidation(unittest.IsolatedAsyncioTestCase):
    async def test_non_object_command_is_ignored(self):
        e = _engine()
        for bad in (42, "play", [1, 2], None):
            await e.handle_command(bad)

    async def test_non_numeric_seek_offset_is_rejected(self):
        e = _engine()
        e._seek = mock.AsyncMock()
        await e.handle_command({"cmd": "seek", "offset": "abc"})
        e._seek.assert_not_called()

    async def test_valid_seek_offset_is_forwarded(self):
        e = _engine()
        e._seek = mock.AsyncMock()
        await e.handle_command({"cmd": "seek", "offset": 12.5})
        e._seek.assert_awaited_once_with(12.5)

    async def test_non_numeric_speed_is_rejected(self):
        e = _engine()
        e._set_speed = mock.AsyncMock()
        await e.handle_command({"cmd": "speed", "value": "fast"})
        e._set_speed.assert_not_called()

    async def test_valid_speed_is_forwarded(self):
        e = _engine()
        e._set_speed = mock.AsyncMock()
        await e.handle_command({"cmd": "speed", "value": 5})
        e._set_speed.assert_awaited_once_with(5)

    async def test_lap_telemetry_bad_arg_types_are_rejected(self):
        e = _engine()
        e._send_lap_telemetry = mock.AsyncMock()
        await e.handle_command({"cmd": "getLapTelemetry", "driver": "44", "lap": "12"})
        e._send_lap_telemetry.assert_not_called()


if __name__ == "__main__":
    unittest.main()
