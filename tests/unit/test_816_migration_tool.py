import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from app.services import event_key_service as eks
from scripts import migrate_event_folder_names as tool


def snapshot(root: Path) -> dict:
    out = {}
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root))
        if path.is_dir():
            out[rel] = "dir"
        else:
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def make_home(root: Path) -> Path:
    home = root / "home"
    for tree in ("cache", "analysis"):
        for key in ("2026-09-06_Monza", "2026-09-26_Baku"):
            session = home / tree / "2026" / key / "Race"
            session.mkdir(parents=True)
            (session / "data.json").write_text(f'{{"tree": "{tree}", "key": "{key}"}}')
    (home / "cache" / "2026" / "schedule.json").write_text('{"events": []}')
    return home


def write_register(home: Path, keys) -> str:
    events = {}
    for key in keys:
        parsed = eks.parse_cache_key(key)
        events[key] = {"folder": key, "location": parsed["location"], "date": parsed["date"],
                       "date_source": "folder", "legacy_shape": parsed["legacy"],
                       "names": {}, "sessions": {}}
    register = {"schema": 1, "year": 2026, "events": events}
    path = eks.register_path(home / "cache", 2026)
    text = json.dumps(register, indent=2, sort_keys=True)
    path.write_text(text)
    return text


def run(argv):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = tool.main(argv)
    return code, buffer.getvalue()


class MigrationToolTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.home = make_home(self.root)
        self.manifest = self.root / "manifest.json"

    def apply(self, *extra):
        return run([str(self.home), "--year", "2026", "--apply", "--manifest", str(self.manifest), *extra])

    def test_dry_run_is_the_default_and_changes_nothing(self):
        before = snapshot(self.root)
        code, out = run([str(self.home), "--year", "2026"])
        self.assertEqual(code, 0)
        self.assertEqual(before, snapshot(self.root))
        self.assertIn("2026-09-06_Monza", out)
        self.assertIn("Monza_2026-09-06", out)
        self.assertIn("2026-09-26_Baku", out)
        self.assertIn("Baku_2026-09-26", out)
        self.assertIn("dry run", out.lower())
        self.assertFalse(self.manifest.exists())

    def test_dry_run_table_lists_both_trees(self):
        _, out = run([str(self.home), "--year", "2026"])
        self.assertEqual(out.count("RENAME"), 4)
        self.assertIn("cache", out)
        self.assertIn("analysis", out)

    def test_apply_renames_cache_and_analysis_consistently(self):
        code, _ = self.apply()
        self.assertEqual(code, 0)
        for tree in ("cache", "analysis"):
            season = self.home / tree / "2026"
            names = sorted(p.name for p in season.iterdir() if p.is_dir())
            self.assertEqual(names, ["Baku_2026-09-26", "Monza_2026-09-06"])
            self.assertTrue((season / "Monza_2026-09-06" / "Race" / "data.json").is_file())
        self.assertTrue((self.home / "cache" / "2026" / "schedule.json").is_file())

    def test_apply_updates_the_register_key_and_folder_field_together(self):
        write_register(self.home, ["2026-09-06_Monza", "2026-09-26_Baku"])
        self.apply()
        register = json.loads(eks.register_path(self.home / "cache", 2026).read_text())
        self.assertEqual(sorted(register["events"]), ["Baku_2026-09-26", "Monza_2026-09-06"])
        for key, entry in register["events"].items():
            self.assertEqual(entry["folder"], key)
            self.assertFalse(entry["legacy_shape"])
        self.assertEqual(register["events"]["Monza_2026-09-06"]["date"], "2026-09-06")
        self.assertEqual(register["events"]["Monza_2026-09-06"]["location"], "Monza")

    def test_a_register_is_not_created_when_there_was_none(self):
        self.apply()
        self.assertFalse(eks.register_path(self.home / "cache", 2026).exists())

    def test_second_apply_is_a_no_op(self):
        write_register(self.home, ["2026-09-06_Monza", "2026-09-26_Baku"])
        self.apply()
        self.manifest.unlink()
        after_first = snapshot(self.root)
        code, out = self.apply()
        self.assertEqual(code, 0)
        self.assertEqual(after_first, snapshot(self.root))
        self.assertFalse(self.manifest.exists())
        self.assertEqual(out.count("RENAME"), 0)

    def test_collision_is_reported_and_never_overwritten_or_merged(self):
        target = self.home / "cache" / "2026" / "Monza_2026-09-06"
        (target / "Race").mkdir(parents=True)
        (target / "Race" / "other.json").write_text("already here")
        source_before = snapshot(self.home / "cache" / "2026" / "2026-09-06_Monza")
        target_before = snapshot(target)
        code, out = self.apply()
        self.assertNotEqual(code, 0)
        self.assertIn("COLLISION", out)
        self.assertEqual(source_before, snapshot(self.home / "cache" / "2026" / "2026-09-06_Monza"))
        self.assertEqual(target_before, snapshot(target))
        self.assertTrue((self.home / "cache" / "2026" / "Baku_2026-09-26").is_dir())
        self.assertTrue((self.home / "analysis" / "2026" / "Monza_2026-09-06").is_dir())

    def test_collision_leaves_the_register_entry_alone(self):
        write_register(self.home, ["2026-09-06_Monza", "2026-09-26_Baku"])
        (self.home / "cache" / "2026" / "Monza_2026-09-06").mkdir()
        self.apply()
        register = json.loads(eks.register_path(self.home / "cache", 2026).read_text())
        self.assertIn("2026-09-06_Monza", register["events"])
        self.assertIn("Baku_2026-09-26", register["events"])
        self.assertNotIn("2026-09-26_Baku", register["events"])

    def test_undo_round_trip_is_byte_identical(self):
        write_register(self.home, ["2026-09-06_Monza", "2026-09-26_Baku"])
        before = snapshot(self.home)
        self.apply()
        self.assertNotEqual(before, snapshot(self.home))
        code, _ = run([str(self.home), "--year", "2026", "--undo", str(self.manifest)])
        self.assertEqual(code, 0)
        after = snapshot(self.home)
        after.pop(self.manifest.name, None)
        self.assertEqual(before, after)

    def test_undo_restores_the_register_modification_time(self):
        import os
        write_register(self.home, ["2026-09-06_Monza", "2026-09-26_Baku"])
        path = eks.register_path(self.home / "cache", 2026)
        os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
        before = path.stat().st_mtime_ns
        self.apply()
        self.assertNotEqual(path.stat().st_mtime_ns, before)
        run([str(self.home), "--year", "2026", "--undo", str(self.manifest)])
        self.assertEqual(path.stat().st_mtime_ns, before)

    def test_manifest_lists_every_rename_and_register_change(self):
        write_register(self.home, ["2026-09-06_Monza", "2026-09-26_Baku"])
        self.apply()
        manifest = json.loads(self.manifest.read_text())
        renames = [op for op in manifest["operations"] if op["type"] == "rename"]
        registers = [op for op in manifest["operations"] if op["type"] == "register"]
        self.assertEqual(len(renames), 4)
        self.assertEqual(len(registers), 1)
        self.assertEqual({op["tree"] for op in renames}, {"cache", "analysis"})
        self.assertIn("before", registers[0])
        self.assertIn("after", registers[0])

    def test_undo_refuses_when_a_target_has_since_gone(self):
        self.apply()
        (self.home / "cache" / "2026" / "Monza_2026-09-06").rename(self.home / "cache" / "2026" / "Elsewhere")
        state = snapshot(self.root)
        code, out = run([str(self.home), "--year", "2026", "--undo", str(self.manifest)])
        self.assertNotEqual(code, 0)
        self.assertEqual(state, snapshot(self.root))

    def test_second_undo_of_the_same_manifest_is_refused(self):
        self.apply()
        run([str(self.home), "--year", "2026", "--undo", str(self.manifest)])
        state = snapshot(self.root)
        code, _ = run([str(self.home), "--year", "2026", "--undo", str(self.manifest)])
        self.assertNotEqual(code, 0)
        self.assertEqual(state, snapshot(self.root))

    def test_undated_folders_are_reported_and_skipped(self):
        for tree in ("cache", "analysis"):
            (self.home / tree / "2026" / "0_Testville").mkdir()
            (self.home / tree / "2026" / "01_Sakhir").mkdir()
        code, out = self.apply()
        self.assertEqual(code, 0)
        self.assertIn("SKIP", out)
        self.assertIn("0_Testville", out)
        for tree in ("cache", "analysis"):
            self.assertTrue((self.home / tree / "2026" / "0_Testville").is_dir())
            self.assertTrue((self.home / tree / "2026" / "01_Sakhir").is_dir())

    def test_new_shape_folders_are_untouched(self):
        new = self.home / "cache" / "2026" / "Zandvoort_2026-08-23"
        (new / "Race").mkdir(parents=True)
        (new / "Race" / "x.json").write_text("x")
        before = snapshot(new)
        self.apply()
        self.assertEqual(before, snapshot(new))
        self.assertEqual(eks.parse_cache_key("Zandvoort_2026-08-23")["legacy"], False)

    def test_location_with_hyphens_and_underscores_is_renamed_via_the_service(self):
        legacy = self.home / "cache" / "2026" / "2026-07-19_Spa-Francorchamps"
        legacy.mkdir()
        self.apply()
        self.assertTrue((self.home / "cache" / "2026" / "Spa-Francorchamps_2026-07-19").is_dir())

    def test_year_not_requested_is_not_touched(self):
        other = self.home / "cache" / "2025" / "2025-03-16_Melbourne"
        other.mkdir(parents=True)
        self.apply()
        self.assertTrue(other.is_dir())

    def test_missing_data_home_is_refused(self):
        code, _ = run([str(self.root / "nope"), "--year", "2026"])
        self.assertNotEqual(code, 0)

    def test_year_argument_is_required(self):
        with self.assertRaises(SystemExit):
            run([str(self.home)])

    def test_apply_is_refused_when_a_server_uses_the_data_home(self):
        proc = self.root / "proc"
        (proc / "4242").mkdir(parents=True)
        (proc / "4242" / "environ").write_bytes(
            b"PORT=2002\0F1UNLEASHED_DATA_HOME=" + str(self.home).encode() + b"\0")
        before = snapshot(self.root)
        code, out = run([str(self.home), "--year", "2026", "--apply", "--manifest", str(self.manifest),
                         "--proc-root", str(proc)])
        self.assertNotEqual(code, 0)
        self.assertIn("4242", out)
        self.assertEqual(before, snapshot(self.root))
        self.assertTrue((self.home / "cache" / "2026" / "2026-09-06_Monza").is_dir())

    def test_undo_is_refused_when_a_server_uses_the_data_home(self):
        self.apply()
        proc = self.root / "proc"
        (proc / "77").mkdir(parents=True)
        (proc / "77" / "environ").write_bytes(b"F1UNLEASHED_DATA_HOME=" + str(self.home).encode() + b"\0")
        code, _ = run([str(self.home), "--year", "2026", "--undo", str(self.manifest), "--proc-root", str(proc)])
        self.assertNotEqual(code, 0)
        self.assertTrue((self.home / "cache" / "2026" / "Monza_2026-09-06").is_dir())

    def test_a_server_on_another_data_home_does_not_block(self):
        proc = self.root / "proc"
        (proc / "4242").mkdir(parents=True)
        (proc / "4242" / "environ").write_bytes(b"F1UNLEASHED_DATA_HOME=/somewhere/else\0")
        code, _ = run([str(self.home), "--year", "2026", "--apply", "--manifest", str(self.manifest),
                       "--proc-root", str(proc)])
        self.assertEqual(code, 0)

    def test_dry_run_states_the_server_check_result(self):
        _, out = run([str(self.home), "--year", "2026"])
        self.assertIn("server check", out.lower())

    def test_uses_the_service_for_the_new_name(self):
        _, out = run([str(self.home), "--year", "2026"])
        self.assertIn(eks.build_cache_key("Monza", "2026-09-06"), out)


if __name__ == "__main__":
    unittest.main()
