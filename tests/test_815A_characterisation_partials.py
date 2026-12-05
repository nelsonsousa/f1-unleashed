import unittest

from tests import _a815_support as s


class TilePartialRenderingUnchangedByPhaseA(unittest.TestCase):
    def test_standings_defaults(self):
        html = s.render_partial(s.TILE_PARTIALS["standings"])
        self.assertEqual(s.root_tile_class(html), "tile w-10")
        self.assertIn('<div class="tile-header">Standings</div>', html)

    def test_standings_with_arguments(self):
        html = s.render_partial(s.TILE_PARTIALS["standings"], size_class="h-60", title="Order")
        self.assertEqual(s.root_tile_class(html), "tile h-60")
        self.assertIn('<div class="tile-header">Order</div>', html)

    def test_track_map_defaults(self):
        html = s.render_partial(s.TILE_PARTIALS["track_map"])
        self.assertEqual(s.root_tile_class(html), "tile w-45")
        self.assertIn('<div class="tile-header">Track Map</div>', html)

    def test_track_map_with_arguments(self):
        html = s.render_partial(s.TILE_PARTIALS["track_map"], size_class="h-40", title="Map")
        self.assertEqual(s.root_tile_class(html), "tile h-40")
        self.assertIn('<div class="tile-header">Map</div>', html)

    def test_telemetry_defaults(self):
        html = s.render_partial(s.TILE_PARTIALS["telemetry"])
        self.assertEqual(s.root_tile_class(html), "tile w-50")
        self.assertIn('id="telemetryTile"', html)

    def test_telemetry_with_width(self):
        self.assertEqual(
            s.root_tile_class(s.render_partial(s.TILE_PARTIALS["telemetry"], size_class="h-40")), "tile h-40")

    def test_race_control_with_width(self):
        html = s.render_partial(s.TILE_PARTIALS["race_control"], size_class="h-40")
        self.assertEqual(s.root_tile_class(html), "tile h-40")
        self.assertIn('id="rcTabs"', html)

    def test_race_control_panes_and_tabs_are_unchanged(self):
        html = s.render_partial(s.TILE_PARTIALS["race_control"], size_class="h-40")
        for ident in ("rcPaneRcm", "rcPaneRadio", "rcPanePecking", "rcPaneChamp"):
            self.assertEqual(s.count_id(html, ident), 1)
        for tab in ("rcm", "radio", "pecking", "champ"):
            self.assertIn(f'data-tab="{tab}"', html)

    def test_track_map_overlay_ids_are_unchanged(self):
        html = s.render_partial(s.TILE_PARTIALS["track_map"], size_class="h-60")
        for ident in ("weatherRadarMap", "trackMap", "trackCalibrating", "weatherOverlay", "weatherLiveData",
                      "liveAirTemp", "liveTrackTemp", "liveHumidity", "livePressure", "weatherForecast",
                      "windOverlay", "liveWind", "liveWindDir", "miniRadar", "miniRadarCanvas", "trackAlerts"):
            with self.subTest(ident=ident):
                self.assertEqual(s.count_id(html, ident), 1)

    def test_position_warning_ids_do_not_render_from_their_tiles(self):
        track = s.render_partial(s.TILE_PARTIALS["track_map"], size_class="h-60")
        tele = s.render_partial(s.TILE_PARTIALS["telemetry"], size_class="h-40")
        for ident in s.POS_WARNING_IDS:
            self.assertEqual(s.count_id(track, ident), 0)
            self.assertEqual(s.count_id(tele, ident), 0)


if __name__ == "__main__":
    unittest.main()
