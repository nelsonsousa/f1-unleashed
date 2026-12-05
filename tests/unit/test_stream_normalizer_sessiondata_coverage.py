"""Stream normalizer sessiondata coverage."""
import unittest
from datetime import datetime

from app.processing.file_reader import RawLine
from app.processing.stream_normalizer import StreamNormalizer


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _line(topic: str, data, envelope_ts: str) -> RawLine:
    return RawLine(topic=topic, data=data, envelope_ts=_dt(envelope_ts))


class SessionDataNeitherSectionSurvives(unittest.TestCase):
    def test_message_with_only_an_empty_series_section_is_not_forwarded(self):
        norm = StreamNormalizer()
        out = norm.process_line(_line(
            "SessionData",
            {"Series": {}},
            "2026-07-18T10:00:00.000Z",
        ))
        self.assertEqual(out, [], "an empty Series section has nothing to keep")


class SessionDataOneEmptySectionDoesNotBlockTheOther(unittest.TestCase):
    def test_empty_series_section_alongside_populated_status_series_still_forwards_status_series(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "SessionData",
            {
                "Series": {},
                "StatusSeries": {"5": {"SessionStatus": "Started"}},
            },
            "2026-07-18T10:00:00.000Z",
        ))
        out = [m for m in norm.flush() if m.topic == "SessionData"]
        self.assertTrue(out, "the populated StatusSeries section must still be forwarded")

        forwarded_status_series: dict = {}
        for msg in out:
            data = msg.data
            if isinstance(data, dict) and isinstance(data.get("StatusSeries"), dict):
                forwarded_status_series.update(data["StatusSeries"])

        self.assertEqual(forwarded_status_series, {"5": {"SessionStatus": "Started"}})


if __name__ == "__main__":
    unittest.main()
