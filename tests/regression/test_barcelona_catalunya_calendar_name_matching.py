import asyncio
import unittest
from unittest import mock

from app.services import calendar_service
from app.services.livetiming_fetcher import LiveTimingFetcher, Meeting, Session


def _meeting(key, name, location):
    session = Session(key=key * 10, name="Qualifying", type="Qualifying",
                      path=f"2026/{name}/Qualifying/", start_date=None, end_date=None,
                      gmt_offset=None)
    return Meeting(key=key, name=name, official_name=name, location=location,
                   country="Spain", circuit=location, sessions=[session])


def _find(fetcher, meeting_name, meeting_key=None):
    return asyncio.run(fetcher.get_session_by_name(2026, meeting_name, "Qualifying", meeting_key))


class CalendarNameDiffersFromIndexName(unittest.TestCase):

    def setUp(self):
        self.fetcher = LiveTimingFetcher()
        self.meetings = [
            _meeting(1287, "Barcelona Grand Prix", "Barcelona"),
            _meeting(1290, "Madrid Grand Prix", "Madrid"),
        ]
        self.patches = [
            mock.patch.object(self.fetcher, "get_meetings", mock.AsyncMock(return_value=self.meetings)),
            mock.patch.object(calendar_service, "location_for_event",
                              side_effect=lambda year, name: {
                                  "Barcelona-Catalunya Grand Prix": "Barcelona",
                                  "Madrid Grand Prix": "Madrid",
                              }.get(name)),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def test_calendar_name_resolves_through_the_calendar_location(self):
        meeting, session = _find(self.fetcher, "Barcelona-Catalunya Grand Prix")
        self.assertEqual(meeting.key, 1287)
        self.assertEqual(session.name, "Qualifying")

    def test_matching_names_still_resolve(self):
        meeting, _ = _find(self.fetcher, "Madrid Grand Prix")
        self.assertEqual(meeting.key, 1290)

    def test_calendar_location_of_a_different_circuit_is_not_found(self):
        self.meetings[:] = [self.meetings[1]]
        self.assertIsNone(_find(self.fetcher, "Barcelona-Catalunya Grand Prix"))

    def test_unknown_event_with_no_calendar_location_is_not_found(self):
        self.assertIsNone(_find(self.fetcher, "Atlantis Grand Prix"))


STORE = {"events": [
    {"event_name": "Monaco Grand Prix", "sessions": [{"location": "Monte Carlo"}]},
    {"event_name": "Barcelona-Catalunya Grand Prix",
     "sessions": [{"location": ""}, {"location": "Barcelona"}]},
    {"event_name": "Empty Grand Prix", "sessions": []},
]}


class LocationForEvent(unittest.TestCase):

    def _loc(self, name):
        with mock.patch.object(calendar_service, "_load_store", return_value=STORE):
            return calendar_service.location_for_event(2026, name)

    def test_returns_the_first_non_empty_session_location(self):
        self.assertEqual(self._loc("Barcelona-Catalunya Grand Prix"), "Barcelona")

    def test_is_case_insensitive(self):
        self.assertEqual(self._loc("monaco grand prix"), "Monte Carlo")

    def test_event_without_sessions_has_no_location(self):
        self.assertIsNone(self._loc("Empty Grand Prix"))

    def test_unknown_event_has_no_location(self):
        self.assertIsNone(self._loc("Atlantis Grand Prix"))
