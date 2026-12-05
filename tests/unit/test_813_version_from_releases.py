from unittest import mock

import pytest
import requests

from app import version

API = "https://api.github.com/repos/nelsonsousa/f1-unleashed/releases/latest"


class _Resp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def _fresh_cache():
    version._cache.update(checked_at=0.0, data=None)
    yield
    version._cache.update(checked_at=0.0, data=None)


def _check(current, response=None, error=None):
    with mock.patch.object(version, "get_version", return_value=current), \
            mock.patch.object(version.requests, "get", return_value=response, side_effect=error) as get:
        return version.check_latest_release(force=True), get


def test_reads_the_latest_release_endpoint():
    _, get = _check("2.1.0", _Resp(200, {"tag_name": "26.20.0-Melbourne"}))
    assert get.call_args.args[0] == API


@pytest.mark.parametrize("current,tag,expected", [
    ("2.1.0", "26.20.0-Melbourne", True),
    ("26.20.0-Melbourne", "26.20.1-Melbourne-repairs", True),
    ("26.20.0", "26.20.0-Melbourne", False),
    ("26.21.0", "26.20.5-Melbourne", False),
    ("2.0.2", "v2.0.3", True),
])
def test_update_available_follows_the_latest_release_tag(current, tag, expected):
    result, _ = _check(current, _Resp(200, {"tag_name": tag}))
    assert result == {
        "version": current,
        "latest": tag,
        "update_available": expected,
        "release_url": f"https://github.com/nelsonsousa/f1-unleashed/releases/tag/{tag}",
    }


NO_UPDATE = {"version": "2.1.0", "latest": None, "update_available": False, "release_url": None}


@pytest.mark.parametrize("response", [
    _Resp(404, {"message": "Not Found"}),
    _Resp(403, {"message": "rate limit"}),
    _Resp(200, {}),
    _Resp(200, []),
])
def test_no_release_or_unusable_answer_reports_no_update(response):
    result, _ = _check("2.1.0", response)
    assert result == NO_UPDATE


def test_network_failure_reports_no_update():
    result, _ = _check("2.1.0", error=requests.ConnectionError("offline"))
    assert result == NO_UPDATE
