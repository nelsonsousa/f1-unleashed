import json

import pytest

from app.processing import handler_profile
from app.processing.handler_profile import HandlerProfile
from app.processing.message_bus import SessionMessageBus


class FakeClock:
    def __init__(self):
        self.t = 0

    def __call__(self):
        return self.t


class Proc:
    def __init__(self, bus, clock):
        self.bus = bus
        self.clock = clock

    def outer(self, data, ts):
        self.clock.t += 100
        self.bus.emit("inner", data, ts)
        self.clock.t += 50

    def inner(self, data, ts):
        self.clock.t += 30


def test_exclusive_time_excludes_nested_dispatch():
    clock = FakeClock()
    bus = SessionMessageBus()
    bus.profile = HandlerProfile(clock=clock)
    p = Proc(bus, clock)
    bus.on("outer", p.outer)
    bus.on("inner", p.inner)
    bus.emit("outer", {}, None)
    got = {k: (ns, calls) for k, ns, calls in bus.profile.rows()}
    assert got["Proc.outer"] == (150, 1)
    assert got["Proc.inner"] == (30, 1)


def test_persist_sink_and_wildcard_are_attributed():
    clock = FakeClock()
    bus = SessionMessageBus()
    bus.profile = HandlerProfile(clock=clock)

    def sink(topic, data, ts):
        clock.t += 7

    def wild(topic, data, ts):
        clock.t += 5

    bus.set_persist_sink(sink)
    bus.tap(wild)
    bus.emit("x", {}, None)
    got = {k: ns for k, ns, _ in bus.profile.rows()}
    assert got["persist_sink"] == 7
    assert any(v == 5 for v in got.values())


def test_handler_exception_still_recorded_and_raised():
    clock = FakeClock()
    bus = SessionMessageBus()
    bus.profile = HandlerProfile(clock=clock)

    def boom(data, ts):
        clock.t += 3
        raise ValueError("x")

    bus.on("t", boom)
    with pytest.raises(ValueError):
        bus.emit("t", {}, None)
    assert sum(ns for _, ns, _ in bus.profile.rows()) == 3


def test_disabled_bus_has_no_profile_overhead_path():
    bus = SessionMessageBus()
    seen = []
    bus.on("t", lambda d, ts: seen.append(d))
    bus.emit("t", 1, None)
    assert seen == [1]
    assert bus.profile is None


def test_report_writes_metrics_and_log(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(handler_profile.settings_store, "DATA_HOME", str(tmp_path))
    clock = FakeClock()
    bus = SessionMessageBus()
    bus.profile = HandlerProfile(clock=clock)
    p = Proc(bus, clock)
    bus.on("outer", p.outer)
    bus.on("inner", p.inner)
    bus.emit("outer", {}, None)
    with caplog.at_level("INFO", logger="app.processing.handler_profile"):
        handler_profile.report(bus.profile, "S1", 1, 10.0)
    assert "processor stats S1" in caplog.text
    f = next((tmp_path / "metrics").glob("processors-*.jsonl"))
    rec = json.loads(f.read_text().splitlines()[0])
    assert rec["session"] == "S1"
    assert rec["handlers"]["Proc.outer"]["calls"] == 1
    assert rec["outside_handlers_cpu_s"] == pytest.approx(10.0 - 180 / 1e9)


def test_env_switch(monkeypatch):
    monkeypatch.setenv("APP_PROCESSOR_STATS", "0")
    assert handler_profile.enabled() is False
    monkeypatch.delenv("APP_PROCESSOR_STATS")
    assert handler_profile.enabled() is True
