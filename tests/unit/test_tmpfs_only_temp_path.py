import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

from app import config, settings
from app.services import track_metadata
from app.trackmap_core import geometry as svg_generator

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _tmp_home_for(data_home, extra_env=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("F1UNLEASHED_")}
    env["F1UNLEASHED_DATA_HOME"] = str(data_home)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env.update(extra_env or {})
    r = subprocess.run([sys.executable, "-c", "from app import settings, config; print(settings.TMP_HOME); print(config.TMP_DIR)"],
                       cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_tmp_dir_is_under_explicit_tmpdir_when_set(tmp_path):
    base = tmp_path / "explicit"
    base.mkdir()
    home, tmp_dir = _tmp_home_for(tmp_path / "a", {"TMPDIR": str(base)})
    assert home == tmp_dir
    assert Path(home).parent == base
    assert Path(home).name.startswith("f1unleashed-")


def test_tmp_dir_without_override_is_shm_or_system_temp_dir(tmp_path):
    env = {"TMPDIR": "", "TEMP": "", "TMP": ""}
    home, tmp_dir = _tmp_home_for(tmp_path / "a", env)
    assert home == tmp_dir
    parent = Path(home).parent
    shm = Path("/dev/shm")
    shm_ok = shm.is_dir() and os.access(shm, os.W_OK) and shutil.disk_usage(shm).free >= settings._TMP_SHM_MIN_FREE
    if shm_ok:
        assert parent == shm
    else:
        assert parent in (Path("/tmp"), Path("/var/tmp"), Path("/usr/tmp"))


def _fake_usage(free):
    return lambda path: shutil._ntuple_diskusage(free + 1, 1, free)


def _patch_shm(monkeypatch, path, free=None, writable=True):
    monkeypatch.setattr(settings, "_TMP_SHM_DIR", path)
    monkeypatch.setattr(settings.shutil, "disk_usage", _fake_usage(settings._TMP_SHM_MIN_FREE if free is None else free))
    monkeypatch.setattr(settings.os, "access", lambda p, mode: writable)
    for key in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.delenv(key, raising=False)


def test_tmp_base_is_shm_when_present_writable_and_large_enough(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path)
    assert settings._tmp_base() == tmp_path


def test_tmp_base_is_shm_at_exactly_the_minimum_free(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path, free=settings._TMP_SHM_MIN_FREE)
    assert settings._tmp_base() == tmp_path


def test_tmp_base_falls_back_when_shm_has_less_than_the_minimum_free(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path, free=settings._TMP_SHM_MIN_FREE - 1)
    assert settings._tmp_base() == Path(tempfile.gettempdir())


def test_tmp_base_falls_back_when_shm_is_not_writable(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path, writable=False)
    assert settings._tmp_base() == Path(tempfile.gettempdir())


def test_tmp_base_falls_back_when_shm_is_absent(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path / "missing")
    assert settings._tmp_base() == Path(tempfile.gettempdir())


def test_tmp_base_falls_back_when_shm_is_a_file(tmp_path, monkeypatch):
    f = tmp_path / "file"
    f.write_text("x")
    _patch_shm(monkeypatch, f)
    assert settings._tmp_base() == Path(tempfile.gettempdir())


def test_tmp_base_falls_back_when_shm_usage_cannot_be_read(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path)

    def boom(path):
        raise OSError("gone")

    monkeypatch.setattr(settings.shutil, "disk_usage", boom)
    assert settings._tmp_base() == Path(tempfile.gettempdir())


def test_tmp_base_explicit_tmpdir_outranks_a_usable_shm(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path)
    explicit = tmp_path / "explicit"
    explicit.mkdir()
    monkeypatch.setenv("TMPDIR", str(explicit))
    monkeypatch.setattr(tempfile, "tempdir", None)
    assert settings._tmp_base() == explicit


def test_stock_docker_shm_of_64_mib_falls_back_to_tmp(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path, free=64 * 1024 * 1024)
    assert settings._tmp_base() == Path(tempfile.gettempdir())


def test_tmp_home_keeps_the_hashed_leaf_under_the_chosen_base(tmp_path, monkeypatch):
    _patch_shm(monkeypatch, tmp_path)
    home = settings._tmp_home()
    assert home.parent == tmp_path
    assert home.name == "f1unleashed-" + hashlib.sha1(str(settings.DATA_HOME.resolve()).encode()).hexdigest()[:8]


def test_sqlite_tmpdir_defaults_to_tmp_home(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("F1UNLEASHED_") and k != "SQLITE_TMPDIR"}
    env["F1UNLEASHED_DATA_HOME"] = str(tmp_path / "a")
    env["PYTHONPATH"] = str(REPO_ROOT)
    r = subprocess.run([sys.executable, "-c", "import os; from app import settings; print(settings.TMP_HOME); print(os.environ['SQLITE_TMPDIR'])"],
                       cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    home, sqlite_tmp = r.stdout.split()
    assert sqlite_tmp == home


def test_sqlite_tmpdir_preset_value_is_kept(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("F1UNLEASHED_")}
    env.update({"F1UNLEASHED_DATA_HOME": str(tmp_path / "a"), "PYTHONPATH": str(REPO_ROOT), "SQLITE_TMPDIR": str(tmp_path / "mine")})
    r = subprocess.run([sys.executable, "-c", "import os; from app import settings; print(os.environ['SQLITE_TMPDIR'])"],
                       cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120, check=False)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == str(tmp_path / "mine")


def test_test_session_never_places_transient_files_in_dev_shm():
    assert not str(settings.TMP_HOME).startswith("/dev/shm")


def test_same_directory_atomic_rename_helpers_do_not_use_the_tmp_dir():
    root = REPO_ROOT / "app" / "services"
    for name in ("livetiming_fetcher.py", "event_key_service.py", "team_radio.py"):
        text = (root / name).read_text()
        assert "TMP_DIR" not in text and "TMP_HOME" not in text


def test_persisted_file_roots_do_not_reference_the_tmp_dir():
    root = REPO_ROOT / "app"
    for rel in ("services/signalr_client.py", "services/live_capture.py", "services/weather_radar.py",
                "services/weather_forecast.py", "services/track_metadata.py", "services/client_metrics.py",
                "processing/analysis_store.py", "logging_config.py"):
        text = (root / rel).read_text()
        assert "TMP_DIR" not in text and "TMP_HOME" not in text and "TRANSIENT_DB_DIR" not in text


def test_tmp_dir_is_stable_for_one_data_home_and_distinct_between_two(tmp_path):
    first = _tmp_home_for(tmp_path / "a")[0]
    again = _tmp_home_for(tmp_path / "a")[0]
    other = _tmp_home_for(tmp_path / "b")[0]
    assert first == again
    assert first != other


def test_tmp_home_environment_variable_is_ignored(tmp_path):
    plain = _tmp_home_for(tmp_path / "a")[0]
    overridden = _tmp_home_for(tmp_path / "a", {"F1UNLEASHED_TMP_HOME": str(tmp_path / "elsewhere")})[0]
    assert overridden == plain


def test_tmp_home_is_not_a_setting_or_env_override_anywhere_in_settings_source():
    assert "F1UNLEASHED_TMP_HOME" not in Path(settings.__file__).read_text()


def test_tmp_dir_is_created_on_demand_by_the_startup_sweep(tmp_path, monkeypatch):
    from app import main
    missing = tmp_path / "gone" / "f1unleashed-x"
    monkeypatch.setattr(config, "TMP_DIR", missing)
    assert main._sweep_tmp_dir(startup=True) == 0
    assert missing.is_dir()


def test_generated_track_svg_default_output_resolves_from_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(svg_generator, "DATA_DIR", tmp_path)
    monkeypatch.setattr(svg_generator, "_build", lambda r: {"notice": {}, "counts": {}, "warnings": []})
    monkeypatch.setattr(svg_generator, "_svg_document", lambda *a, **k: "<svg/>")
    src = tmp_path / "x.json"
    src.write_text(json.dumps({}))
    out = svg_generator.generate_svg(src)
    assert Path(out["path"]) == tmp_path / "fia_track_svgs" / "x.svg"
    assert Path(out["path"]).read_text() == "<svg/>"


def test_track_metadata_default_output_resolves_from_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(track_metadata, "DATA_DIR", tmp_path / "data")
    pts = [[100 + 50 * math.cos(a / 20 * 2 * math.pi), 100 + 50 * math.sin(a / 20 * 2 * math.pi)] for a in range(20)]
    src = tmp_path / "x.json"
    src.write_text(json.dumps({"graphical_elements": {"track_centreline": {"points_pdf": pts}}}))
    track_metadata.build_track_metadata(src)
    assert (tmp_path / "data" / "track_metadata" / "x.json").is_file()


def _sh_has_tmpfs(text):
    return ('F1UNLEASHED_TMPFS_SIZE="${F1UNLEASHED_TMPFS_SIZE:-2g}"' in text
            and '--tmpfs "/tmp:' in text and "size=$F1UNLEASHED_TMPFS_SIZE" in text)


def _ps1_has_tmpfs(text):
    return ("$env:F1UNLEASHED_TMPFS_SIZE" in text and '"2g"' in text
            and '--tmpfs "/tmp:' in text and "size=$TmpfsSize" in text)


def _compose_has_tmpfs(text):
    services = yaml.safe_load(text)["services"]
    for name in ("pytest", "batch"):
        entries = services[name].get("tmpfs") or []
        if not any(e.startswith("/tmp:") and "size=${F1UNLEASHED_TMPFS_SIZE:-2g}" in e for e in entries):
            return False
    return True


def test_docker_run_sh_mounts_tmp_as_tmpfs_with_size_variable():
    assert _sh_has_tmpfs((REPO_ROOT / "docker-run.sh").read_text())


def test_docker_run_ps1_mounts_tmp_as_tmpfs_with_size_variable():
    assert _ps1_has_tmpfs((REPO_ROOT / "docker-run.ps1").read_text())


def test_compose_pytest_and_batch_mount_tmp_as_tmpfs_with_size_variable():
    assert _compose_has_tmpfs((REPO_ROOT / "docker-compose.test.yml").read_text())


def test_tmpfs_checks_fail_when_the_entry_is_removed():
    sh = (REPO_ROOT / "docker-run.sh").read_text()
    ps1 = (REPO_ROOT / "docker-run.ps1").read_text()
    compose = (REPO_ROOT / "docker-compose.test.yml").read_text()
    assert not _sh_has_tmpfs("\n".join(ln for ln in sh.splitlines() if "--tmpfs" not in ln))
    assert not _ps1_has_tmpfs("\n".join(ln for ln in ps1.splitlines() if "--tmpfs" not in ln))
    assert not _compose_has_tmpfs(compose.replace("size=${F1UNLEASHED_TMPFS_SIZE:-2g}", "size=64m"))
    entry = "      - /tmp:mode=1777,size=${F1UNLEASHED_TMPFS_SIZE:-2g}\n"
    assert not _compose_has_tmpfs(compose.replace(entry, "", 1))
