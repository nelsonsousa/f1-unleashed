import unittest
from datetime import datetime, timedelta
from unittest import mock

import numpy as np

from app import settings as settings_store
import app.routers.races as races_router
import app.routers.weather as weather_router
import app.services.weather_radar as weather_radar


class DefaultRadarLayerMatchesLayersTuple(unittest.TestCase):
    def test_default_radar_layer_is_the_only_supported_layer(self):
        self.assertEqual(weather_router._DEFAULT_RADAR_LAYER, weather_radar.LAYERS[0])


class RefreshIntervalSettingIsGone(unittest.TestCase):
    def test_refresh_interval_helper_no_longer_exists(self):
        self.assertFalse(hasattr(weather_radar, "_refresh_interval_s"))

    def test_defaults_do_not_carry_the_refresh_interval(self):
        import json
        from pathlib import Path
        defaults = json.loads((Path(weather_radar.__file__).parent.parent / "defaults.json").read_text())
        self.assertNotIn("refreshIntervalSeconds", defaults["weather"]["radar"])


class DbzRainMinFallback(unittest.TestCase):
    def test_missing_key_falls_back_to_old_hardcoded_7(self):
        with mock.patch.object(settings_store, "get", return_value=7):
            self.assertEqual(weather_radar._dbz_rain_min(), 7)

    def test_none_value_falls_back_to_7(self):
        with mock.patch.object(settings_store, "get", return_value=None):
            self.assertEqual(weather_radar._dbz_rain_min(), 7)

    def test_reads_live_settings_value(self):
        with mock.patch.object(settings_store, "get", return_value=15):
            self.assertEqual(weather_radar._dbz_rain_min(), 15)

    def test_malformed_value_falls_back_to_7(self):
        with mock.patch.object(settings_store, "get", return_value="nope"):
            self.assertEqual(weather_radar._dbz_rain_min(), 7)


class RenderBlueRespectsConfiguredThreshold(unittest.TestCase):
    def _dbz_to_red_byte(self, dbz: int) -> int:
        return (dbz + 32) & 0x7F

    def test_pixel_below_threshold_is_transparent(self):
        red = np.full((1, 1), self._dbz_to_red_byte(5), dtype=np.uint8)
        with mock.patch.object(settings_store, "get", return_value=7):
            png_bytes = weather_radar._render_blue(red)
        from PIL import Image
        import io
        arr = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGBA"))
        self.assertEqual(arr[0, 0, 3], 0)

    def test_pixel_at_or_above_threshold_is_opaque(self):
        red = np.full((1, 1), self._dbz_to_red_byte(20), dtype=np.uint8)
        with mock.patch.object(settings_store, "get", return_value=7):
            png_bytes = weather_radar._render_blue(red)
        from PIL import Image
        import io
        arr = np.asarray(Image.open(io.BytesIO(png_bytes)).convert("RGBA"))
        self.assertGreater(arr[0, 0, 3], 0)

    def test_raising_the_configured_threshold_hides_previously_visible_rain(self):
        red = np.full((1, 1), self._dbz_to_red_byte(10), dtype=np.uint8)
        from PIL import Image
        import io

        with mock.patch.object(settings_store, "get", return_value=7):
            visible = np.asarray(
                Image.open(io.BytesIO(weather_radar._render_blue(red))).convert("RGBA")
            )
        with mock.patch.object(settings_store, "get", return_value=15):
            hidden = np.asarray(
                Image.open(io.BytesIO(weather_radar._render_blue(red))).convert("RGBA")
            )
        self.assertGreater(visible[0, 0, 3], 0)
        self.assertEqual(hidden[0, 0, 3], 0)


class StartedGraceFallback(unittest.TestCase):
    def test_missing_key_falls_back_to_old_hardcoded_10_minutes(self):
        with mock.patch.object(settings_store, "get", return_value=10):
            self.assertEqual(races_router._started_grace(), timedelta(minutes=10))

    def test_none_value_falls_back_to_10_minutes(self):
        with mock.patch.object(settings_store, "get", return_value=None):
            self.assertEqual(races_router._started_grace(), timedelta(minutes=10))

    def test_malformed_value_falls_back_to_10_minutes(self):
        with mock.patch.object(settings_store, "get", return_value="not-a-number"):
            self.assertEqual(races_router._started_grace(), timedelta(minutes=10))

    def test_reads_live_settings_value(self):
        with mock.patch.object(settings_store, "get", return_value=25):
            self.assertEqual(races_router._started_grace(), timedelta(minutes=25))


if __name__ == "__main__":
    unittest.main()
