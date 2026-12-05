import asyncio
from pathlib import Path

from app.routers import weather


class _Fetcher:
    def __init__(self, root):
        self.root = root

    def find_cached_session_path(self, session):
        return self.root


def test_regenerated_tiles_are_revalidated_not_cached_as_immutable(tmp_path, monkeypatch):
    (tmp_path / "weather").mkdir()
    (tmp_path / "weather" / "20261106T161156Z_precipitationIntensity.svg").write_text("<g/>")
    import app.services.livetiming_fetcher as lf
    monkeypatch.setattr(lf, "livetiming_fetcher", _Fetcher(tmp_path))
    resp = weather.radar_tile(session="s", file="20261106T161156Z_precipitationIntensity.svg")
    cc = resp.headers["cache-control"]
    assert "immutable" not in cc
    assert "no-cache" in cc
