import logging
import unittest

from tests.regression.test_scrubber_green_flag_marginal_start import (
    _Harness, _line, _session_info)

CLOCK = _line("ExtrapolatedClock", "2026-05-01T16:00:00.000000",
              {"Utc": "2026-05-01T15:59:58.0000000Z", "Remaining": "01:00:00"})


def _status(ts, status):
    return _line("SessionStatus", ts, {"Status": status, "Started": status})


class SessionEventsIgnoreScheduledStartDate(_Harness):

    async def test_green_kept_when_start_date_is_hours_after_real_start(self):
        lines = [CLOCK,
                 _line("SessionInfo", "2026-05-01T16:00:00.000000",
                       _session_info("Inactive", "2026-05-01T18:30:00", "-04:00:00")),
                 _status("2026-05-01T16:00:04.417000", "Started")]
        self.assertIn("GREEN", await self._run_and_get_event_rows(lines))

    async def test_green_kept_when_start_date_is_before_real_start(self):
        lines = [CLOCK,
                 _line("SessionInfo", "2026-05-01T16:00:00.000000",
                       _session_info("Inactive", "2026-05-01T10:00:00", "-04:00:00")),
                 _status("2026-05-01T16:00:04.417000", "Started")]
        self.assertIn("GREEN", await self._run_and_get_event_rows(lines))

    async def test_red_and_chequered_kept_when_start_date_is_after_them(self):
        lines = [CLOCK,
                 _line("SessionInfo", "2026-05-01T16:00:00.000000",
                       _session_info("Inactive", "2026-05-01T14:30:00", "-04:00:00")),
                 _status("2026-05-01T16:00:04.417000", "Started"),
                 _status("2026-05-01T16:05:00.000000", "Aborted"),
                 _status("2026-05-01T16:10:00.000000", "Finished")]
        events = await self._run_and_get_event_rows(lines)
        for marker in ("GREEN", "RED", "CHEQUERED"):
            with self.subTest(marker=marker):
                self.assertIn(marker, events)

    async def test_green_kept_when_start_date_is_missing(self):
        info = _session_info("Inactive", "2026-05-01T12:30:00", "-04:00:00")
        del info["StartDate"]
        lines = [CLOCK, _line("SessionInfo", "2026-05-01T16:00:00.000000", info),
                 _status("2026-05-01T16:00:04.417000", "Started")]
        self.assertIn("GREEN", await self._run_and_get_event_rows(lines))

    async def test_green_kept_and_no_parse_warning_when_start_date_is_garbage(self):
        lines = [CLOCK,
                 _line("SessionInfo", "2026-05-01T16:00:00.000000",
                       _session_info("Inactive", "not-a-date", "xx:yy")),
                 _status("2026-05-01T16:00:04.417000", "Started")]
        with self.assertLogs("app.processing.preprocessor", level=logging.DEBUG) as cm:
            logging.getLogger("app.processing.preprocessor").debug("sentinel")
            events = await self._run_and_get_event_rows(lines)
        self.assertIn("GREEN", events)
        self.assertFalse([m for m in cm.output if "startDate" in m or "StartDate" in m],
                         cm.output)


if __name__ == "__main__":
    unittest.main()
