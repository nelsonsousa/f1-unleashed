import importlib
import json
import sys
import tempfile
import textwrap
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.processing import processor_loader
from app.processing.message_bus import SessionMessageBus
from app.processing.processor_loader import ProcessorContext, discover, load_processors

STUB = """
from app.processing.processors.base import Processor
from {pkg} import ORDER


class {name}(Processor):
    def subscribe(self):
        self._bus.on("shared", self._handle)

    def _handle(self, data, clock):
        ORDER.append("{name}")
"""


class TempPackage:
    def __init__(self, test):
        self.dir = Path(tempfile.mkdtemp())
        self.name = "stubpkg_" + uuid.uuid4().hex[:8]
        self.root = self.dir / self.name
        self.root.mkdir()
        (self.root / "__init__.py").write_text("ORDER = []\n")
        sys.path.insert(0, str(self.dir))
        test.addCleanup(self.cleanup)

    def add(self, module, source):
        (self.root / f"{module}.py").write_text(textwrap.dedent(source))

    def add_stub(self, module, name):
        self.add(module, STUB.format(name=name, pkg=self.name))

    def package(self):
        importlib.invalidate_caches()
        return importlib.import_module(self.name)

    def cleanup(self):
        sys.path.remove(str(self.dir))
        for key in [k for k in sys.modules if k == self.name or k.startswith(self.name + ".")]:
            del sys.modules[key]


def context(session_type="practice", bus=None):
    return ProcessorContext(bus or SessionMessageBus(), session_type,
                            Path("/nope/2026/Event/Practice1"), 2026)


def config(directory, priorities, default=None):
    path = Path(directory) / "priorities.json"
    body = {"priorities": priorities}
    if default is not None:
        body["default_priority"] = default
    path.write_text(json.dumps(body))
    return path


def fire(bus, topic="shared"):
    bus.emit(topic, {}, datetime(2026, 7, 5, tzinfo=timezone.utc))


class UniformLoading(unittest.TestCase):
    def test_every_processor_in_the_package_is_discovered_and_built(self):
        names = {c.__name__ for c in discover()}
        self.assertIn("TimingProcessor", names)
        self.assertIn("LivePositionProcessor", names)
        for ds_only in ("DeltaModelProcessor", "DriverReferenceProcessor", "DriverModeProcessor",
                        "PitStopLossProcessor", "TrackCalibrationProcessor", "TimedCalibrationProcessor"):
            self.assertNotIn(ds_only, names)
        built = {type(p).__name__ for p in load_processors(context())}
        self.assertEqual(built, names)

    def test_a_stub_module_is_found_without_any_other_change(self):
        tmp = TempPackage(self)
        tmp.add_stub("alpha", "Alpha")
        tmp.add_stub("beta", "Beta")
        cfg = config(tmp.dir, {})
        built = load_processors(context(), tmp.package(), cfg)
        self.assertEqual([type(p).__name__ for p in built], ["Alpha", "Beta"])

    def test_imported_base_class_is_not_loaded_twice(self):
        tmp = TempPackage(self)
        tmp.add_stub("alpha", "Alpha")
        tmp.add("child", """
            from {pkg}.alpha import Alpha


            class Child(Alpha):
                pass
            """.replace("{pkg}", tmp.name))
        names = [c.__name__ for c in discover(tmp.package())]
        self.assertEqual(sorted(names), ["Alpha", "Child"])


class Absence(unittest.TestCase):
    def test_removing_a_module_leaves_the_others_working(self):
        tmp = TempPackage(self)
        tmp.add_stub("alpha", "Alpha")
        tmp.add_stub("beta", "Beta")
        (tmp.root / "alpha.py").unlink()
        cfg = config(tmp.dir, {"Alpha": 1, "Beta": 2})
        bus = SessionMessageBus()
        built = load_processors(context(bus=bus), tmp.package(), cfg)
        for p in built:
            p.subscribe()
        fire(bus)
        self.assertEqual([type(p).__name__ for p in built], ["Beta"])
        self.assertEqual(sys.modules[tmp.name].ORDER, ["Beta"])

    def test_a_module_that_fails_to_import_is_logged_and_skipped(self):
        tmp = TempPackage(self)
        tmp.add_stub("alpha", "Alpha")
        tmp.add("broken", "raise ImportError('gone')\n")
        cfg = config(tmp.dir, {})
        with self.assertLogs("app.processing.processor_loader", "ERROR"):
            built = load_processors(context(), tmp.package(), cfg)
        self.assertEqual([type(p).__name__ for p in built], ["Alpha"])

    def test_the_preprocessor_runs_with_a_processor_removed(self):
        from app.processing import preprocessor
        real = processor_loader.load_processors
        kept = lambda ctx, *a, **k: [p for p in real(ctx, *a, **k)
                                     if type(p).__name__ != "TyreProcessor"]
        proc = preprocessor.SessionPreProcessor.__new__(preprocessor.SessionPreProcessor)
        proc._bus = SessionMessageBus()
        proc._session_type = "practice"
        proc._session_path = Path("/nope/2026/Event/Practice1")
        proc._year = 2026
        proc._on_session_info = lambda *a: None
        original = preprocessor.load_processors
        preprocessor.load_processors = kept
        self.addCleanup(setattr, preprocessor, "load_processors", original)
        proc._init_processors()
        names = {type(p).__name__ for p in proc._processors}
        self.assertNotIn("TyreProcessor", names)
        self.assertIn("TimingProcessor", names)
        self.assertEqual([type(p).__name__ for p in proc._waiting], ["TrackDataProcessor", "PublisherProcessor"])


class Priorities(unittest.TestCase):
    def order(self, priorities, default=None, names=("Alpha", "Beta")):
        tmp = TempPackage(self)
        for n in names:
            tmp.add_stub(n.lower(), n)
        cfg = config(tmp.dir, priorities, default)
        bus = SessionMessageBus()
        for p in load_processors(context(bus=bus), tmp.package(), cfg):
            p.subscribe()
        fire(bus)
        return sys.modules[tmp.name].ORDER[:]

    def test_changing_a_number_changes_the_dispatch_order(self):
        tmp = TempPackage(self)
        tmp.add_stub("alpha", "Alpha")
        tmp.add_stub("beta", "Beta")
        pkg = tmp.package()
        results = []
        for priorities in ({"Alpha": 5, "Beta": 7}, {"Alpha": 7, "Beta": 5}):
            order = pkg.ORDER
            order.clear()
            bus = SessionMessageBus()
            for p in load_processors(context(bus=bus), pkg, config(tmp.dir, priorities)):
                p.subscribe()
            fire(bus)
            results.append(order[:])
        self.assertEqual(results, [["Alpha", "Beta"], ["Beta", "Alpha"]])

    def test_an_unlisted_processor_loads_after_the_listed_ones(self):
        self.assertEqual(self.order({"Beta": 99999}), ["Beta", "Alpha"])

    def test_a_default_priority_in_the_file_is_used_for_unlisted(self):
        self.assertEqual(self.order({"Beta": 50}, default=10), ["Alpha", "Beta"])

    def test_ties_break_by_class_name(self):
        self.assertEqual(self.order({"Alpha": 3, "Beta": 3}), ["Alpha", "Beta"])

    def test_a_missing_config_still_loads_everything(self):
        tmp = TempPackage(self)
        tmp.add_stub("alpha", "Alpha")
        with self.assertLogs("app.processing.processor_loader", "ERROR"):
            built = load_processors(context(), tmp.package(), tmp.dir / "absent.json")
        self.assertEqual(len(built), 1)

    def test_the_shipped_file_lists_only_real_processors(self):
        listed, _ = processor_loader.load_priorities()
        self.assertTrue(set(listed) <= {c.__name__ for c in discover()})


class MissingTopics(unittest.TestCase):
    def test_every_processor_builds_and_subscribes_on_a_silent_bus(self):
        expected = {c.__name__ for c in discover()}
        for session_type in ("practice", "qualifying", "sprint", "race", "sprint_qualifying"):
            with self.subTest(session_type=session_type):
                bus = SessionMessageBus()
                built = load_processors(context(session_type, bus))
                self.assertEqual({type(p).__name__ for p in built}, expected)
                for p in built:
                    p.skip_animations = True
                    p.subscribe()
                    self.assertFalse(p.pending_work)
                    p.on_session_end(datetime(2026, 7, 5, tzinfo=timezone.utc))
