"""Conftest."""
import pytest


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "real_data: needs the local F1 archive and is slow; opt in with -m real_data")


def pytest_collection_finish(session):
    import sys
    settings = sys.modules.get("app.settings")
    if settings is not None:
        settings.DEFAULTS["ds"]["url"], settings._cache = "", None


def pytest_collection_modifyitems(config, items):
    if "real_data" in (config.getoption("-m") or ""):
        return
    skip = pytest.mark.skip(reason="real-data test: opt in with -m real_data")
    for item in items:
        if "real_data" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _no_real_publisher():
    """No real publisher."""
    from app import settings
    saved = settings.DEFAULTS["ds"]["url"], settings._cache
    settings.DEFAULTS["ds"]["url"], settings._cache = "", None
    yield
    settings.DEFAULTS["ds"]["url"], settings._cache = saved
