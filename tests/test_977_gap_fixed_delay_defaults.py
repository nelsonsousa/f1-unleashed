import json
import unittest

from app import settings as settings_store


class FixedLiveDelayShippedDefaults(unittest.TestCase):

    def _file(self):
        with open(settings_store._DEFAULTS_FILE, encoding="utf-8") as f:
            return json.load(f)

    def test_ac4_defaults_json_holds_live_delay_seconds_of_five(self):
        live = self._file()["live"]
        self.assertEqual(live["delaySeconds"], 5)
        self.assertNotIsInstance(live["delaySeconds"], bool)

    def test_ac4_loaded_defaults_expose_the_same_live_delay(self):
        self.assertEqual(settings_store._load_defaults()["live"]["delaySeconds"], 5)

    def test_ac4_adaptive_buffer_keys_are_gone_from_the_audio_defaults(self):
        audio = self._file()["audio"]
        for key in ("adaptiveBuffer", "bufferMinSeconds", "bufferMaxSeconds", "bufferStartSeconds", "segmentSeconds"):
            self.assertNotIn(key, audio)

    def test_ac4_live_delay_is_a_single_setting_in_the_live_block(self):
        live = self._file()["live"]
        self.assertEqual([k for k in live if "delay" in k.lower()], ["delaySeconds"])


if __name__ == "__main__":
    unittest.main()
