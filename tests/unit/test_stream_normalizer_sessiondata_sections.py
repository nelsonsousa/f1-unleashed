"""Stream normalizer sessiondata sections."""
import unittest
from datetime import datetime

from app.processing.file_reader import RawLine
from app.processing.stream_normalizer import StreamNormalizer


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _line(topic: str, data, envelope_ts: str) -> RawLine:
    return RawLine(topic=topic, data=data, envelope_ts=_dt(envelope_ts))


class SessionDataBothSectionsInOneMessage(unittest.TestCase):

    def test_message_with_both_sections_forwards_both_series_and_status_series(self):
        norm = StreamNormalizer()
        norm.process_line(_line(
            "SessionData",
            {
                "Series": {"1": {"QualifyingPart": 2}},
                "StatusSeries": {"32": {"SessionStatus": "Started"}},
            },
            "2026-07-18T10:00:00.000Z",
        ))
        out = [m for m in norm.flush() if m.topic == "SessionData"]

        self.assertTrue(out, "expected the SessionData message to be forwarded")

        forwarded_series: dict = {}
        forwarded_status_series: dict = {}
        for msg in out:
            data = msg.data
            if not isinstance(data, dict):
                continue
            series = data.get("Series")
            if isinstance(series, dict):
                forwarded_series.update(series)
            status_series = data.get("StatusSeries")
            if isinstance(status_series, dict):
                forwarded_status_series.update(status_series)

        self.assertEqual(
            forwarded_series, {"1": {"QualifyingPart": 2}},
            "the Series section (QualifyingPart entry) must survive a message "
            "that also carries StatusSeries -- currently it is silently "
            "discarded because _entry_index_keys only returns one section",
        )
        self.assertEqual(
            forwarded_status_series, {"32": {"SessionStatus": "Started"}},
            "the StatusSeries section must still be forwarded too",
        )


class SessionDataSeparateWatermarksPerSection(unittest.TestCase):

    def test_series_only_message_after_status_series_only_message_is_not_suppressed(self):
        norm = StreamNormalizer()

        out = list(norm.process_line(_line(
            "SessionData",
            {"StatusSeries": {"32": {"SessionStatus": "Started"}}},
            "2026-07-18T10:00:00.000Z",
        )))

        out += norm.process_line(_line(
            "SessionData",
            {"Series": {"1": {"QualifyingPart": 2}}},
            "2026-07-18T10:05:00.000Z",
        ))

        out += norm.flush()
        out = [m for m in out if m.topic == "SessionData"]
        self.assertEqual(len(out), 2, "expected both SessionData messages forwarded")

        second = [out[1]]
        self.assertTrue(
            second,
            "the Series-only message must be forwarded -- it must not be "
            "suppressed by a watermark ('32') that was actually recorded "
            "for the unrelated StatusSeries section",
        )

        forwarded_series: dict = {}
        for msg in second:
            data = msg.data
            if isinstance(data, dict) and isinstance(data.get("Series"), dict):
                forwarded_series.update(data["Series"])

        self.assertEqual(
            forwarded_series, {"1": {"QualifyingPart": 2}},
            "the QualifyingPart entry (index '1') must reach downstream even "
            "though a StatusSeries entry with the numerically-higher index "
            "'32' was forwarded earlier for the same topic",
        )


if __name__ == "__main__":
    unittest.main()
