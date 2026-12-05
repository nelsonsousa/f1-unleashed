"""Calendar service year partition."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app.services import calendar_service
from app.services import document_service
from app.services import event_key_service


def _vevent(session_type, event_name, start, end=None, location=None, uid=None):
    lines = [
        "BEGIN:VEVENT",
        f"UID:{uid or (session_type + event_name + start)}@test",
        "DTSTAMP:20260101T000000Z",
        f"DTSTART:{start}",
    ]
    if end:
        lines.append(f"DTEND:{end}")
    lines.append(f"SUMMARY:F1: {session_type} ({event_name})")
    if location:
        lines.append(f"LOCATION:{location}")
    lines.append("END:VEVENT")
    return "\n".join(lines)


def _ics(events):
    body = "\n".join(_vevent(**e) for e in events)
    return "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//test//EN\n" + body + "\nEND:VCALENDAR\n"


YEAR = 2099
OTHER_YEAR = 2100
PAST_YEAR = 2020

BAHRAIN = [
    {"session_type": "Practice 1", "event_name": "Bahrain Grand Prix",
     "start": "20990306T113000Z", "end": "20990306T143000Z", "location": "Sakhir"},
    {"session_type": "Race", "event_name": "Bahrain Grand Prix",
     "start": "20990308T150000Z", "end": "20990308T170000Z", "location": "Sakhir"},
]

SAUDI = [
    {"session_type": "Practice 1", "event_name": "Saudi Arabian Grand Prix",
     "start": "20990320T170000Z", "end": "20990320T183000Z", "location": "Jeddah"},
    {"session_type": "Race", "event_name": "Saudi Arabian Grand Prix",
     "start": "20990322T180000Z", "end": "20990322T200000Z", "location": "Jeddah"},
]

OTHER_YEAR_EVENT = [{
    "session_type": "Race", "event_name": "Some Other-Year Race",
    "start": "21000101T120000Z", "end": "21000101T140000Z", "location": "Melbourne",
}]

PAST_EVENT = [
    {"session_type": "Practice 1", "event_name": "Old Testing Event",
     "start": "20200101T090000Z", "end": "20200101T113000Z", "location": "Sakhir"},
]


class _BaseCalendarServiceTest(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.cache_dir = Path(self._tmpdir.name)

        self._cache_dir_patch = mock.patch.object(calendar_service, "CACHE_DIR", self.cache_dir)
        self._cache_dir_patch.start()
        self.addCleanup(self._cache_dir_patch.stop)

        calendar_service._year_locks.clear()
        calendar_service._schedule_cache.clear()

    def _refresh_with_feed(self, year, events):
        with mock.patch.object(calendar_service, "_fetch", return_value=_ics(events)):
            return calendar_service.refresh_store(year)

    def _read_store(self, year):
        return calendar_service._load_store(year)

    def _event(self, store, name):
        return next(e for e in store["events"] if e["event_name"] == name)


class AC1FreshFileCreation(_BaseCalendarServiceTest):
    """Ac1 fresh file creation."""

    def test_creates_and_populates_year_file_when_none_exists(self):
        path = self.cache_dir / str(YEAR) / "schedule.json"
        self.assertFalse(path.exists())

        store, changed = self._refresh_with_feed(YEAR, BAHRAIN)

        self.assertTrue(path.exists())
        on_disk = self._read_store(YEAR)
        self.assertEqual(len(on_disk["events"]), 1)
        event = on_disk["events"][0]
        self.assertEqual(event["event_name"], "Bahrain Grand Prix")
        self.assertEqual(event["status"], "active")
        self.assertEqual(len(event["sessions"]), 2)
        self.assertEqual(changed, {"Bahrain Grand Prix"})

    def test_uses_current_year_partition_only(self):
        """Uses current year partition only."""
        mixed_feed = BAHRAIN + OTHER_YEAR_EVENT
        self._refresh_with_feed(YEAR, mixed_feed)

        store = self._read_store(YEAR)
        names = {e["event_name"] for e in store["events"]}
        self.assertEqual(names, {"Bahrain Grand Prix"})
        self.assertFalse((self.cache_dir / str(OTHER_YEAR)).exists())


class AC2FullFetchThenDiff(_BaseCalendarServiceTest):
    """Ac2 full fetch then diff."""

    def test_unchanged_event_keeps_first_seen_utc_new_event_is_added(self):
        self._refresh_with_feed(YEAR, BAHRAIN)
        first_store = self._read_store(YEAR)
        original_first_seen = self._event(first_store, "Bahrain Grand Prix")["first_seen_utc"]

        with mock.patch.object(
            calendar_service, "_fetch", return_value=_ics(BAHRAIN + SAUDI)
        ) as fetch_mock:
            store, changed = calendar_service.refresh_store(YEAR)
            self.assertEqual(fetch_mock.call_count, 1, "one full-feed fetch, not a per-year fetch")

        bahrain = self._event(store, "Bahrain Grand Prix")
        saudi = self._event(store, "Saudi Arabian Grand Prix")

        self.assertEqual(bahrain["first_seen_utc"], original_first_seen)
        self.assertEqual(saudi["first_seen_utc"], saudi["last_seen_utc"])
        self.assertEqual(changed, {"Saudi Arabian Grand Prix"})


class AC3InsertUpdateStatusSemantics(_BaseCalendarServiceTest):
    """Ac3 insert update status semantics."""

    def test_insert_sets_matching_first_and_last_seen(self):
        store, _ = self._refresh_with_feed(YEAR, BAHRAIN)
        e = self._event(store, "Bahrain Grand Prix")
        self.assertEqual(e["first_seen_utc"], e["last_seen_utc"])
        self.assertEqual(e["status"], "active")

    def test_update_retains_first_seen_but_bumps_last_seen(self):
        self._refresh_with_feed(YEAR, BAHRAIN)
        original = self._read_store(YEAR)
        original_first_seen = self._event(original, "Bahrain Grand Prix")["first_seen_utc"]
        original_last_seen = self._event(original, "Bahrain Grand Prix")["last_seen_utc"]

        time.sleep(0.01)

        changed_bahrain = [dict(BAHRAIN[0]), dict(BAHRAIN[1])]
        changed_bahrain[1]["start"] = "20990308T160000Z"
        changed_bahrain[1]["end"] = "20990308T180000Z"

        store, changed = self._refresh_with_feed(YEAR, changed_bahrain)
        e = self._event(store, "Bahrain Grand Prix")

        self.assertEqual(e["first_seen_utc"], original_first_seen)
        self.assertNotEqual(e["last_seen_utc"], original_last_seen)
        self.assertEqual(e["status"], "active")
        self.assertIn("Bahrain Grand Prix", changed)


class AC4ConcurrentRefreshIsSerialized(_BaseCalendarServiceTest):
    """Ac4 concurrent refresh is serialized."""

    def test_two_real_threads_do_not_interleave_critical_section(self):
        original_merge = calendar_service._merge
        events_log = []
        log_lock = threading.Lock()

        def instrumented_merge(store, fresh):
            with log_lock:
                events_log.append(("start", threading.current_thread().name))
            time.sleep(0.05)
            result = original_merge(store, fresh)
            with log_lock:
                events_log.append(("end", threading.current_thread().name))
            return result

        with mock.patch.object(calendar_service, "_fetch", return_value=_ics(BAHRAIN)), \
             mock.patch.object(calendar_service, "_merge", side_effect=instrumented_merge):
            threads = [
                threading.Thread(target=calendar_service.refresh_store, args=(YEAR,), name=f"t{i}")
                for i in range(2)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)

        self.assertEqual(len(events_log), 4, "both threads' merges must have run")
        self.assertEqual(events_log[0][0], "start")
        self.assertEqual(events_log[1], ("end", events_log[0][1]))
        self.assertEqual(events_log[2][0], "start")
        self.assertEqual(events_log[3], ("end", events_log[2][1]))
        self.assertNotEqual(events_log[0][1], events_log[2][1])

    def test_final_file_is_not_corrupted_after_concurrent_refresh(self):
        with mock.patch.object(calendar_service, "_fetch", return_value=_ics(BAHRAIN)):
            threads = [
                threading.Thread(target=calendar_service.refresh_store, args=(YEAR,))
                for _ in range(4)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)

        store = self._read_store(YEAR)
        self.assertEqual(len(store["events"]), 1)
        self.assertEqual(store["events"][0]["event_name"], "Bahrain Grand Prix")
        self.assertEqual(len(store["events"][0]["sessions"]), 2)

    def test_locks_are_scoped_per_year_not_global(self):
        lock_a = calendar_service._lock_for_year(YEAR)
        lock_b = calendar_service._lock_for_year(OTHER_YEAR)
        self.assertIsNot(lock_a, lock_b)
        self.assertIs(calendar_service._lock_for_year(YEAR), lock_a)


class AC5MergeReturnsChangedKeysOnly(_BaseCalendarServiceTest):
    """Ac5 merge returns changed keys only."""

    def test_return_value_matches_inserted_and_updated_only(self):
        to_be_removed = [{
            "session_type": "Race", "event_name": "To Be Removed Grand Prix",
            "start": "20991001T150000Z", "end": "20991001T170000Z", "location": "Nowhere",
        }]
        self._refresh_with_feed(YEAR, BAHRAIN + to_be_removed)

        updated_bahrain = [dict(BAHRAIN[0]), dict(BAHRAIN[1])]
        updated_bahrain[0]["start"] = "20990306T120000Z"
        updated_bahrain[0]["end"] = "20990306T150000Z"
        feed = updated_bahrain + SAUDI

        store, changed = self._refresh_with_feed(YEAR, feed)

        self.assertEqual(changed, {"Bahrain Grand Prix", "Saudi Arabian Grand Prix"})

        removed = self._event(store, "To Be Removed Grand Prix")
        self.assertEqual(removed["status"], "removed")


class AC6CancellationMarksRemovedNeverDeletes(_BaseCalendarServiceTest):
    """Ac6 cancellation marks removed never deletes."""

    def test_removed_event_stays_in_file_with_last_seen_frozen(self):
        self._refresh_with_feed(YEAR, BAHRAIN + SAUDI)
        first_store = self._read_store(YEAR)
        saudi_last_seen_before = self._event(first_store, "Saudi Arabian Grand Prix")["last_seen_utc"]

        store, changed = self._refresh_with_feed(YEAR, BAHRAIN)

        saudi = self._event(store, "Saudi Arabian Grand Prix")
        self.assertEqual(saudi["status"], "removed")
        self.assertEqual(saudi["last_seen_utc"], saudi_last_seen_before)
        self.assertNotIn("Saudi Arabian Grand Prix", changed)
        self.assertIsNotNone(saudi.get("removed_utc"))

        on_disk = self._read_store(YEAR)
        self.assertTrue(
            any(e["event_name"] == "Saudi Arabian Grand Prix" for e in on_disk["events"]),
            "removed event must remain in the file, never deleted",
        )


class AC11LocationAndFormatDerivationPreserved(_BaseCalendarServiceTest):
    """Ac11 location and format derivation preserved."""

    def test_known_location_maps_to_country(self):
        store, _ = self._refresh_with_feed(YEAR, [{
            "session_type": "Race", "event_name": "British Grand Prix",
            "start": "20990705T140000Z", "end": "20990705T160000Z",
            "location": "Silverstone",
        }])
        event = self._event(store, "British Grand Prix")
        row = calendar_service._event_to_schedule_row(event, 1)
        self.assertEqual(row["Country"], "United Kingdom")

    def test_unknown_location_maps_to_empty_country(self):
        store, _ = self._refresh_with_feed(YEAR, [{
            "session_type": "Race", "event_name": "Mystery Grand Prix",
            "start": "20990705T140000Z", "end": "20990705T160000Z",
            "location": "Nowhereville",
        }])
        event = self._event(store, "Mystery Grand Prix")
        row = calendar_service._event_to_schedule_row(event, 1)
        self.assertEqual(row["Country"], "")

    def test_sprint_session_present_yields_sprint_qualifying_format(self):
        store, _ = self._refresh_with_feed(YEAR, [
            {"session_type": "Sprint", "event_name": "Sprint Grand Prix",
             "start": "20990705T130000Z", "end": "20990705T140000Z", "location": "Baku"},
            {"session_type": "Race", "event_name": "Sprint Grand Prix",
             "start": "20990705T150000Z", "end": "20990705T170000Z", "location": "Baku"},
        ])
        event = self._event(store, "Sprint Grand Prix")
        row = calendar_service._event_to_schedule_row(event, 1)
        self.assertEqual(row["EventFormat"], "sprint_qualifying")

    def test_no_sprint_session_yields_conventional_format(self):
        store, _ = self._refresh_with_feed(YEAR, BAHRAIN)
        event = self._event(store, "Bahrain Grand Prix")
        row = calendar_service._event_to_schedule_row(event, 1)
        self.assertEqual(row["EventFormat"], "conventional")


class AC12StoreShapeKeptInSyncAcrossReaders(_BaseCalendarServiceTest):
    """Ac12 store shape kept in sync across readers."""

    def test_document_service_reads_the_same_per_year_store(self):
        store, _ = self._refresh_with_feed(YEAR, BAHRAIN)

        read_back = document_service._load_calendar_store(YEAR)

        self.assertEqual(
            {e["event_name"] for e in read_back["events"]},
            {e["event_name"] for e in store["events"]},
        )

    def test_event_key_service_reads_the_same_per_year_store(self):
        store, _ = self._refresh_with_feed(YEAR, BAHRAIN)

        read_back = event_key_service._load_calendar_store(YEAR)

        self.assertEqual(
            {e["event_name"] for e in read_back["events"]},
            {e["event_name"] for e in store["events"]},
        )

    def test_readers_do_not_see_a_different_years_events(self):
        self._refresh_with_feed(YEAR, BAHRAIN)
        self._refresh_with_feed(OTHER_YEAR, OTHER_YEAR_EVENT)

        store_a = document_service._load_calendar_store(YEAR)
        names_a = {e["event_name"] for e in store_a["events"]}
        self.assertNotIn("Some Other-Year Race", names_a)


class AC13YearScopedCadenceResolution(_BaseCalendarServiceTest):
    """Ac13 year scoped cadence resolution."""

    def test_get_event_schedule_only_returns_the_requested_years_events(self):
        with mock.patch.object(calendar_service, "_fetch", return_value=_ics(BAHRAIN)):
            schedule_a = calendar_service.get_event_schedule(YEAR, force=True)
        with mock.patch.object(calendar_service, "_fetch", return_value=_ics(OTHER_YEAR_EVENT)):
            schedule_b = calendar_service.get_event_schedule(OTHER_YEAR, force=True)

        self.assertEqual(set(schedule_a["EventName"]), {"Bahrain Grand Prix"})
        self.assertEqual(set(schedule_b["EventName"]), {"Some Other-Year Race"})


class AC14PastEventsNeverReDiffed(_BaseCalendarServiceTest):
    """Ac14 past events never re diffed."""

    def test_past_event_present_with_changed_data_in_feed_is_left_untouched(self):
        self._refresh_with_feed(PAST_YEAR, PAST_EVENT)
        original = self._read_store(PAST_YEAR)
        original_event = self._event(original, "Old Testing Event")

        changed_past = [dict(PAST_EVENT[0])]
        changed_past[0]["location"] = "Some Other Circuit"

        store, changed = self._refresh_with_feed(PAST_YEAR, changed_past)

        current = self._event(store, "Old Testing Event")
        self.assertEqual(current["sessions"], original_event["sessions"])
        self.assertEqual(current["last_seen_utc"], original_event["last_seen_utc"])
        self.assertEqual(current["status"], "active")
        self.assertNotIn("Old Testing Event", changed)

    def test_past_event_still_present_in_feed_is_exempt_from_removal_too(self):
        self._refresh_with_feed(PAST_YEAR, PAST_EVENT)

        store, changed = self._refresh_with_feed(PAST_YEAR, PAST_EVENT)

        past = self._event(store, "Old Testing Event")
        self.assertEqual(past["status"], "active")
        self.assertNotIn("Old Testing Event", changed)


class NegativeAndEdgeCases(_BaseCalendarServiceTest):
    """Negative and edge cases."""

    def test_empty_feed_raises_and_does_not_create_a_file(self):
        path = self.cache_dir / str(YEAR) / "schedule.json"
        with mock.patch.object(calendar_service, "_fetch", return_value=_ics([])):
            with self.assertRaises(RuntimeError):
                calendar_service.refresh_store(YEAR)
        self.assertFalse(path.exists())

    def test_feed_with_no_events_for_requested_year_is_a_valid_empty_state(self):
        store, changed = self._refresh_with_feed(YEAR, OTHER_YEAR_EVENT)
        self.assertEqual(store["events"], [])
        self.assertEqual(changed, set())

    def test_get_available_years_excludes_years_with_only_removed_events(self):
        self._refresh_with_feed(YEAR, BAHRAIN)
        self._refresh_with_feed(YEAR, OTHER_YEAR_EVENT)

        years = calendar_service.get_available_years()
        self.assertNotIn(YEAR, years)

    def test_get_available_years_sorted_descending_and_active_only(self):
        self._refresh_with_feed(OTHER_YEAR, OTHER_YEAR_EVENT)
        self._refresh_with_feed(YEAR, BAHRAIN)

        years = calendar_service.get_available_years()
        self.assertEqual(years, [OTHER_YEAR, YEAR])


if __name__ == "__main__":
    unittest.main()
