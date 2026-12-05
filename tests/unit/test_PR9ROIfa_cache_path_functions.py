import tempfile
import unittest
from pathlib import Path

from app.services import event_key_service as eks


class CachePathFunctionsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_season_path_is_root_slash_year(self):
        self.assertEqual(eks.season_path(self.root, 2026), self.root / "2026")

    def test_season_path_accepts_year_as_string(self):
        self.assertEqual(eks.season_path(self.root, "2026"), self.root / "2026")

    def test_event_path_is_season_slash_cache_key(self):
        self.assertEqual(
            eks.event_path(self.root, 2026, "2026-09-06_Monza"),
            self.root / "2026" / "2026-09-06_Monza",
        )

    def test_session_path_is_event_slash_session(self):
        self.assertEqual(
            eks.session_path(self.root, 2026, "2026-09-06_Monza", "Practice1"),
            self.root / "2026" / "2026-09-06_Monza" / "Practice1",
        )

    def test_session_path_strips_whitespace_from_session_name(self):
        self.assertEqual(
            eks.session_path(self.root, 2026, "2026-09-06_Monza", "Sprint Qualifying"),
            self.root / "2026" / "2026-09-06_Monza" / "SprintQualifying",
        )

    def test_path_functions_do_not_create_directories(self):
        eks.season_path(self.root, 2026)
        eks.event_path(self.root, 2026, "2026-09-06_Monza")
        eks.session_path(self.root, 2026, "2026-09-06_Monza", "Race")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_path_functions_accept_string_root(self):
        self.assertEqual(eks.season_path(str(self.root), 2026), self.root / "2026")

    def test_season_dirs_lists_only_directories(self):
        (self.root / "2025").mkdir()
        (self.root / "2026").mkdir()
        (self.root / "stray.txt").write_text("x")
        self.assertEqual(sorted(p.name for p in eks.season_dirs(self.root)), ["2025", "2026"])

    def test_season_dirs_missing_root_is_empty(self):
        self.assertEqual(eks.season_dirs(self.root / "absent"), [])

    def test_legacy_session_path_inside_root_is_returned_resolved(self):
        self.assertEqual(
            eks.legacy_session_path(self.root, "flat_session"),
            (self.root / "flat_session").resolve(),
        )

    def test_legacy_session_path_escaping_root_is_refused(self):
        self.assertIsNone(eks.legacy_session_path(self.root, "../outside"))

    def test_legacy_session_path_root_itself_is_refused(self):
        self.assertIsNone(eks.legacy_session_path(self.root, "."))


if __name__ == "__main__":
    unittest.main()
