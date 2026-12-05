"""Processor version weather."""

import unittest
from pathlib import Path
from unittest import mock

from app.processing import preprocessor

VERSION_AT_HEAD_9AE4228 = "77c54d8f5a85cf6a"


class ProcessorVersionScope(unittest.TestCase):
    def setUp(self):
        saved = preprocessor._PROC_VERSION
        self.addCleanup(setattr, preprocessor, "_PROC_VERSION", saved)

    def version(self, changed=None):
        original = Path.read_bytes

        def read(path):
            data = original(path)
            return data + b"x" if path.name == changed else data

        preprocessor._PROC_VERSION = None
        with mock.patch.object(Path, "read_bytes", read):
            return preprocessor.processor_code_version()

    def test_ac_f1a_the_version_differs_from_the_one_before_the_fix(self):
        self.assertNotEqual(self.version(), VERSION_AT_HEAD_9AE4228)

    def test_ac_f1b_a_change_to_weather_ingest_alone_changes_the_version(self):
        self.assertNotEqual(self.version("weather_ingest.py"), self.version())

    def test_ac_f1c_a_change_to_session_py_alone_does_not_change_the_version(self):
        self.assertEqual(self.version("session.py"), self.version())

    def test_ac_f1c_the_services_that_do_not_write_rows_stay_out_of_the_hash(self):
        base = self.version()
        for name in ("weather_forecast.py", "weather_radar.py", "live_capture.py"):
            self.assertEqual(self.version(name), base, name)

    def hashed_files(self):
        base = Path(preprocessor.__file__).parent
        return ([p.name for p in sorted((base / "processors").glob("*.py"))]
                + ["preprocessor.py", "stream_normalizer.py", "file_reader.py",
                   "delta_model.py", "normal_projection.py"])

    def test_ac_f1_the_already_hashed_files_still_move_the_version(self):
        base = self.version()
        names = self.hashed_files()
        self.assertGreater(len(names), 10)
        self.assertIn("delta_model.py", names)
        self.assertIn("normal_projection.py", names)
        for name in names:
            self.assertNotEqual(self.version(name), base, name)

    def test_ac_f1_every_hashed_file_and_weather_ingest_move_the_version(self):
        base = self.version()
        for name in self.hashed_files() + ["weather_ingest.py"]:
            self.assertNotEqual(self.version(name), base, name)

    def test_ac_f1_the_version_is_stable_between_two_computations(self):
        self.assertEqual(self.version(), self.version())


if __name__ == "__main__":
    unittest.main()
