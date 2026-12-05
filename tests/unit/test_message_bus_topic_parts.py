from datetime import datetime, timedelta, timezone

import pytest

from app.processing.message_bus import SessionMessageBus

T0 = datetime(2026, 7, 4, 14, 0, 0, tzinfo=timezone.utc)


def at(seconds):
    return T0 + timedelta(seconds=seconds)


def test_family_subscription_receives_every_sub_topic_with_the_parts_passed():
    bus = SessionMessageBus()
    seen = []
    bus.on("driverStatus", lambda car, data, ct: seen.append((car, data)))
    bus.emit("driverStatus:44", "PIT", at(0))
    bus.emit("driverStatus:1", "TRACK", at(1))
    bus.emit("driverLaps:44", {}, at(2))
    assert seen == [("44", "PIT"), ("1", "TRACK")]


def test_a_trailing_wildcard_is_the_same_as_the_shorter_subscription():
    bus = SessionMessageBus()
    seen = []
    bus.on("telemetryLap:*:*", lambda car, lap, data, ct: seen.append((car, lap)))
    bus.emit("telemetryLap:44:5", [], at(0))
    bus.emit("telemetryLap:1:2", [], at(1))
    assert seen == [("44", "5"), ("1", "2")]


def test_a_component_after_a_wildcard_is_ignored():
    bus = SessionMessageBus()
    seen = []
    bus.on("telemetryLap:*:5", lambda car, lap, data, ct: seen.append((car, lap)))
    bus.emit("telemetryLap:44:9", [], at(0))
    assert seen == [("44", "9")]


def test_naming_car_and_lap_receives_only_that_message():
    bus = SessionMessageBus()
    seen = []
    bus.on("telemetryLap:44:5", lambda data, ct: seen.append(data))
    bus.emit("telemetryLap:44:5", "a", at(0))
    bus.emit("telemetryLap:44:6", "b", at(1))
    bus.emit("telemetryLap:1:5", "c", at(2))
    assert seen == ["a"]


def test_naming_the_car_receives_all_laps_of_that_car_with_the_lap_passed():
    bus = SessionMessageBus()
    seen = []
    bus.on("telemetryLap:44", lambda lap, data, ct: seen.append(lap))
    bus.emit("telemetryLap:44:3", [], at(0))
    bus.emit("telemetryLap:1:3", [], at(1))
    bus.emit("telemetryLap:44:4", [], at(2))
    assert seen == ["3", "4"]


def test_a_subscription_longer_than_the_message_matches_nothing():
    bus = SessionMessageBus()
    seen = []
    bus.on("driverStatus:5:3", lambda data, ct: seen.append(data))
    bus.emit("driverStatus:5", "x", at(0))
    bus.emit("driverStatus:5:3", "y", at(1))
    assert seen == ["y"]
    other = []
    bus.on("driverLaps:44:7", lambda data, ct: other.append(data))
    bus.emit("driverLaps:44", {}, at(2))
    assert other == []


def test_a_bare_wildcard_or_an_empty_component_is_refused():
    bus = SessionMessageBus()
    with pytest.raises(ValueError):
        bus.on("*", lambda *a: None)
    with pytest.raises(ValueError):
        bus.on("*:44", lambda *a: None)
    with pytest.raises(ValueError):
        bus.on("telemetryLap::5", lambda *a: None)
    with pytest.raises(ValueError):
        bus.on("", lambda *a: None)


def test_handlers_run_by_ascending_priority_then_registration_order():
    bus = SessionMessageBus()
    order = []
    bus.on("driverStatus", lambda car, d, ct: order.append("p1-first"), priority=1)
    bus.on("driverStatus:44", lambda d, ct: order.append("p0"))
    bus.on("driverStatus:44", lambda d, ct: order.append("p2"), priority=2)
    bus.on("driverStatus", lambda car, d, ct: order.append("p1-second"), priority=1)
    bus.on("driverStatus", lambda car, d, ct: order.append("p-1"), priority=-1)
    bus.emit("driverStatus:44", "PIT", at(0))
    assert order == ["p-1", "p0", "p1-first", "p1-second", "p2"]


def test_clock_handler_fires_once_per_clock_advance():
    bus = SessionMessageBus()
    ticks = []
    bus.on_clock(lambda ct: ticks.append(ct))
    bus.emit("a", 1, at(0))
    bus.emit("b", 1, at(0))
    bus.emit("c", 1, at(1))
    bus.emit("d", 1, at(0.5))
    bus.emit("e", 1, at(2))
    assert ticks == [at(0), at(1), at(2)]


def test_clock_handler_runs_after_a_priority_zero_handler_of_the_same_message():
    bus = SessionMessageBus()
    order = []
    bus.on_clock(lambda ct: order.append("clock"))
    bus.on("driverStatus", lambda car, d, ct: order.append("status"))
    bus.emit("driverStatus:44", "PIT", at(0))
    assert order == ["status", "clock"]


def test_tap_sees_every_message_with_the_full_topic():
    bus = SessionMessageBus()
    seen = []
    bus.tap(lambda topic, data, ct: seen.append(topic))
    bus.emit("driverStatus:44", "PIT", at(0))
    bus.emit("Heartbeat", {}, at(1))
    assert seen == ["driverStatus:44", "Heartbeat"]


def test_session_start_is_the_clock_of_the_first_message_dispatched():
    bus = SessionMessageBus()
    assert bus.session_start is None
    bus.emit("a", 1, at(5))
    bus.emit("b", 1, at(9))
    assert bus.session_start == at(5)


def test_unsubscribe_from_inside_a_handler_stops_later_calls_and_not_the_current_one():
    bus = SessionMessageBus()
    seen = []

    def once(car, data, ct):
        seen.append(car)
        bus.off("driverStatus:*", once)

    other = []
    bus.on("driverStatus", once)
    bus.on("driverStatus", lambda car, d, ct: other.append(car))
    bus.emit("driverStatus:1", "A", at(0))
    bus.emit("driverStatus:2", "B", at(1))
    assert seen == ["1"]
    assert other == ["1", "2"]


def test_off_clock_stops_the_clock_handler():
    bus = SessionMessageBus()
    ticks = []

    def tick(ct):
        ticks.append(ct)
        bus.off_clock(tick)

    bus.on_clock(tick)
    bus.emit("a", 1, at(0))
    bus.emit("a", 1, at(1))
    assert ticks == [at(0)]


def test_subscribing_after_traffic_is_seen_by_later_messages():
    bus = SessionMessageBus()
    bus.emit("driverStatus:1", "A", at(0))
    seen = []
    bus.on("driverStatus", lambda car, d, ct: seen.append(car))
    bus.emit("driverStatus:2", "B", at(1))
    assert seen == ["2"]


def test_has_subscriber_and_topic_count():
    bus = SessionMessageBus()
    bus.on("driverStatus", lambda *a: None)
    assert bus.has_subscriber("driverStatus:44") is True
    assert bus.has_subscriber("driverLaps:44") is False
    assert bus.topic_count == 1
    bus.on("Heartbeat", lambda d, ct: None)
    assert bus.has_subscriber("Heartbeat") is True
    assert bus.topic_count == 2


def test_handler_exception_is_raised():
    bus = SessionMessageBus()

    def boom(car, d, ct):
        raise RuntimeError("x")

    bus.on("driverStatus", boom)
    with pytest.raises(RuntimeError):
        bus.emit("driverStatus:1", "A", at(0))
