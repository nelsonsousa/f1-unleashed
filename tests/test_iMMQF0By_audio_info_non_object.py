import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.processing.session import SessionEngine


class NonObjectAudioInfo(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name)
        self.engine = SessionEngine(self.path, "s")
        (self.path / "commentary.aac").write_bytes(b"x")

    def _build(self, info_text):
        (self.path / "audio_info.json").write_text(info_text)
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout="30\n")):
            return self.engine._build_audio_segments()

    def test_valid_json_that_is_not_an_object_yields_no_anchor(self):
        for text in ("[1]", "42", "null", '"x"', "true"):
            with self.subTest(text=text):
                self.assertEqual(self._build(text),
                                 [{"start_utc": None, "duration": 30.0}])

    def test_object_info_still_supplies_anchor(self):
        self.assertEqual(self._build('{"start_utc": "2026-10-04T13:00:00Z"}'),
                         [{"start_utc": "2026-10-04T13:00:00Z", "duration": 30.0}])
