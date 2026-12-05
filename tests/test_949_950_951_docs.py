"""949 950 951 docs."""
import re

from tests._settings_hardening_support import REPO_ROOT

DOC = (REPO_ROOT / "DOCUMENTATION.md").read_text()
DEPLOY = (REPO_ROOT / "deploy" / "README.md").read_text()


def table_row_with(text, needle):
    return any(ln.lstrip().startswith("|") and needle in ln for ln in text.splitlines())


def test_whole_get_body_sentence_replaces_the_strip_those_keys_advice():
    assert ("A client must send only the keys it changes. "
            "A whole GET body, with or without the URL keys removed, is refused with 400.") in DOC
    assert "strip those keys first" not in DOC


def test_settings_section_describes_the_allowlist_model():
    assert re.search(r"allowlist", DOC, re.I)
    assert "which host receives the F1 token and API keys" not in DOC


def test_settings_table_lists_the_signalr_paths_and_archive_url():
    for key in ("signalr.connectionPath", "signalr.negotiatePath", "weather.archiveUrl"):
        assert table_row_with(DOC, key), key


def test_cache_location_content_type_and_origin_rules_are_documented():
    paras = [p for p in re.split(r"\n\s*\n", DOC) if "cache-location" in p]
    assert any("application/json" in p and "Origin" in p and "415" in p for p in paras)


def test_host_default_and_allowlist_variable_are_documented():
    paras = re.split(r"\n\s*\n", DOC)
    assert any("F1UNLEASHED_ALLOWED_HOSTS" in p and "HOST=0.0.0.0" in p and "127.0.0.1" in p
               for p in paras)


def test_webhook_behaviour_is_documented():
    assert re.search(r"no scheme or host check", DOC)


def test_deploy_readme_requires_the_allowlist_before_deploying():
    assert "F1UNLEASHED_ALLOWED_HOSTS" in DEPLOY
    assert re.search(r"Host:? `?\$host", DEPLOY)
    assert "the default `f1unleashed.sh` binds to" not in DEPLOY
