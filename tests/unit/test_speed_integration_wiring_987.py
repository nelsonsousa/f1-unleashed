import unittest
from pathlib import Path
from unittest import mock

from app.processing import preprocessor


class VersionHash(unittest.TestCase):
    def test_speed_integration_module_exists_under_processing(self):
        root = Path(preprocessor.__file__).parent
        self.assertTrue((root / "speed_integration.py").is_file())

    def test_code_version_covers_speed_integration(self):
        saved = preprocessor._PROC_VERSION
        self.addCleanup(setattr, preprocessor, "_PROC_VERSION", saved)
        original = Path.read_bytes

        def version(change):
            def read(self):
                data = original(self)
                return data + b"x" if self.name == change else data
            preprocessor._PROC_VERSION = None
            with mock.patch.object(Path, "read_bytes", read):
                return preprocessor.processor_code_version()

        self.assertNotEqual(version("speed_integration.py"), version(None))

    def test_code_version_still_covers_model_and_projection(self):
        saved = preprocessor._PROC_VERSION
        self.addCleanup(setattr, preprocessor, "_PROC_VERSION", saved)
        original = Path.read_bytes

        def version(change):
            def read(self):
                data = original(self)
                return data + b"x" if self.name == change else data
            preprocessor._PROC_VERSION = None
            with mock.patch.object(Path, "read_bytes", read):
                return preprocessor.processor_code_version()

        base = version(None)
        for name in ("delta_model.py", "normal_projection.py"):
            self.assertNotEqual(version(name), base, name)


PRE_CHANGE_VERSION = "39b045e63aef9f24"
NEW_MODULES = ("live_position_processor.py", "live_telemetry_processor.py")


def version_with_change(name):
    saved = preprocessor._PROC_VERSION
    original = Path.read_bytes

    def read(self):
        data = original(self)
        return data + b"x" if self.name == name else data

    try:
        preprocessor._PROC_VERSION = None
        with mock.patch.object(Path, "read_bytes", read):
            return preprocessor.processor_code_version()
    finally:
        preprocessor._PROC_VERSION = saved


class NewProcessorsInVersionHash(unittest.TestCase):
    def test_new_processor_modules_exist_in_the_processors_directory(self):
        root = Path(preprocessor.__file__).parent / "processors"
        for name in NEW_MODULES:
            self.assertTrue((root / name).is_file(), name)

    def test_code_version_covers_each_new_processor_module(self):
        base = version_with_change(None)
        for name in NEW_MODULES:
            self.assertNotEqual(version_with_change(name), base, name)

    def test_code_version_covers_the_shared_channel_helper_when_it_exists(self):
        helper = Path(preprocessor.__file__).parent.parent / "processing" / "car_channels.py"
        if not helper.is_file():
            self.skipTest("no shared helper module was created")
        self.assertNotEqual(version_with_change("car_channels.py"), version_with_change(None))

    def test_code_version_differs_from_the_value_before_this_change(self):
        saved = preprocessor._PROC_VERSION
        self.addCleanup(setattr, preprocessor, "_PROC_VERSION", saved)
        preprocessor._PROC_VERSION = None
        self.assertNotEqual(preprocessor.processor_code_version(), PRE_CHANGE_VERSION)

    def test_end_join_constant_is_part_of_the_hashed_projection_module(self):
        self.assertNotEqual(version_with_change("speed_integration.py"), version_with_change(None))


class DeltaModelSliceUnchanged(unittest.TestCase):
    def test_delta_model_slice_is_not_widened_to_the_end_join(self):
        src = (Path(preprocessor.__file__).parent / "delta_model.py").read_text()
        self.assertNotIn("END_JOIN_S", src)
        self.assertIn("TEL_JOIN_S", src)


if __name__ == "__main__":
    unittest.main()
