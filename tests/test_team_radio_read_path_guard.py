import asyncio
import unittest
from unittest import mock

from fastapi import HTTPException

import app.routers.livetiming as livetiming_router
from app.routers.livetiming import get_team_radio


class GetTeamRadioPathGuard(unittest.TestCase):
    def test_rejects_traversal(self):
        for bad in (
            "../../../etc/passwd",
            "..",
            "TeamRadio/../../../../x",
            "../../Users/x/.zshenv",
            "foo/bar.mp3",
        ):
            with mock.patch.object(
                livetiming_router.session_manager, "_find_session_path"
            ) as find_mock:
                with self.assertRaises(HTTPException) as cm:
                    asyncio.run(get_team_radio("some-session", bad))
                self.assertEqual(cm.exception.status_code, 400,
                                  f"traversal filename accepted: {bad!r}")
                find_mock.assert_not_called()

    def test_accepts_legit_filename_for_existing_clip(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as d:
            session_path = Path(d) / "session"
            radio_dir = session_path / "TeamRadio"
            radio_dir.mkdir(parents=True)
            clip = radio_dir / "a.mp3"
            clip.write_bytes(b"\x00")

            with mock.patch.object(
                livetiming_router.session_manager,
                "_find_session_path",
                return_value=session_path,
            ):
                response = asyncio.run(get_team_radio("some-session", "a.mp3"))
            self.assertEqual(response.path, str(clip))

    def test_unknown_session_is_404_not_400(self):
        with mock.patch.object(
            livetiming_router.session_manager,
            "_find_session_path",
            return_value=None,
        ):
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(get_team_radio("does-not-exist", "a.mp3"))
        self.assertEqual(cm.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
