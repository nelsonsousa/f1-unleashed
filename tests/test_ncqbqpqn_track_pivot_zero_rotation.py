"""Ncqbqpqn track pivot zero rotation."""
import tempfile
import unittest
from pathlib import Path

from app.services import weather_contours

TRACKS_DIR = Path(__file__).resolve().parent.parent / "static" / "images" / "tracks"


def _write_track_svg(tmp_dir: str, transform: str) -> Path:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        f'<g id="track-root" transform="{transform}">'
        '<path class="track" data-sector="1" d="M 0 0 L 100 0 L 100 50 L 0 50"/>'
        '</g></svg>'
    )
    path = Path(tmp_dir) / "pivot.svg"
    path.write_text(svg)
    return path


class TrackPivotZeroRotationTests(unittest.TestCase):
    def test_track_pivot_returns_bbox_centre_for_zero_rotation_synthetic_svg(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            svg_path = _write_track_svg(tmp_dir, "translate(0,0)")
            result = weather_contours.track_pivot(str(svg_path))

        self.assertIsNotNone(
            result,
            "track_pivot() returned None for a zero-rotation circuit -- "
            "the #track-root transform has no rotate(...) token to match, "
            "so the rain-radar overlay is silently disabled for this "
            "circuit (card ncQbQpQn)",
        )
        self.assertAlmostEqual(result[0], 50.0, places=1)
        self.assertAlmostEqual(result[1], 25.0, places=1)


class TrackPivotRotatedCircuitNonRegressionTests(unittest.TestCase):
    def test_track_pivot_returns_bbox_centre_for_rotated_synthetic_svg(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            svg_path = _write_track_svg(tmp_dir, "translate(0,0) rotate(92)")
            result = weather_contours.track_pivot(str(svg_path))

        self.assertIsNotNone(result)
        self.assertAlmostEqual(result[0], 50.0, places=1)
        self.assertAlmostEqual(result[1], 25.0, places=1)


class TrackRawBboxCurveCommandTests(unittest.TestCase):
    def _write_svg(self, tmp_dir: str, d_attr: str) -> Path:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<g id="track-root" transform="translate(0,0)">'
            f'<path class="track" data-sector="1" d="{d_attr}"/>'
            '</g></svg>'
        )
        path = Path(tmp_dir) / "curve.svg"
        path.write_text(svg)
        return path

    def test_track_raw_bbox_handles_arc_command_without_corrupting_bbox(self):
        d_attr = "M 0 0 L 100 0 A 50 50 0 0 1 200 100 L 300 100"
        with tempfile.TemporaryDirectory() as tmp_dir:
            svg_path = self._write_svg(tmp_dir, d_attr)
            result = weather_contours.track_raw_bbox(str(svg_path))

        self.assertIsNotNone(result)
        minx, miny, maxx, maxy = result
        self.assertEqual(
            (minx, miny, maxx, maxy), (0.0, 0.0, 300.0, 100.0),
            "track_raw_bbox() mis-parsed an arc (A) command: the arc's own "
            "7 numeric arguments desynchronise the (x, y) vertex pairing "
            "for the rest of the path, corrupting the bbox with no error "
            "(card ncQbQpQn, cluster A2)",
        )


class TrackRawBboxClassNameFilterTests(unittest.TestCase):
    def _write_svg(self, tmp_dir: str) -> Path:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<g id="track-root" transform="translate(0,0)">'
            '<path class="track-outline" data-sector="1" '
            'd="M 9000 9000 L 9100 9100"/>'
            '<path class="track" data-sector="1" d="M 0 0 L 100 100"/>'
            '</g></svg>'
        )
        path = Path(tmp_dir) / "classfilter.svg"
        path.write_text(svg)
        return path

    def test_track_raw_bbox_excludes_track_outline_class_from_track_bbox(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            svg_path = self._write_svg(tmp_dir)
            result = weather_contours.track_raw_bbox(str(svg_path))

        self.assertIsNotNone(result)
        self.assertEqual(
            result, (0.0, 0.0, 100.0, 100.0),
            "track_raw_bbox() included a class=\"track-outline\" path's "
            "coordinates in the class=\"track\" bbox: the "
            "class=\"[^\"]*\\btrack\\b[^\"]*\" filter's \\btrack\\b also "
            "matches inside \"track-outline\" because '-' is a non-word "
            "character, so it is not selecting what its author intended "
            "(card ncQbQpQn, cluster A2)",
        )


class TrackPivotAndRawBboxMissingFileTests(unittest.TestCase):
    def test_track_raw_bbox_returns_none_for_missing_svg_file(self):
        missing_path = str(TRACKS_DIR / "DoesNotExist.svg")
        self.assertIsNone(weather_contours.track_raw_bbox(missing_path))

    def test_track_pivot_returns_none_for_missing_svg_file(self):
        missing_path = str(TRACKS_DIR / "DoesNotExist.svg")
        self.assertIsNone(weather_contours.track_pivot(missing_path))


if __name__ == "__main__":
    unittest.main()
