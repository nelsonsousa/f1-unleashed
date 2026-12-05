#!/usr/bin/env python3
import argparse
import base64
import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import event_key_service as eks

TREES = ("cache", "analysis")
MANIFEST_SCHEMA = 1
SERVER_ENV = "F1UNLEASHED_DATA_HOME"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _ancestor_pids(proc_root: Path) -> set:
    pids = {os.getpid()}
    pid = os.getpid()
    for _ in range(64):
        try:
            stat = Path("/proc", str(pid), "stat").read_text()
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        if pid <= 1 or pid in pids:
            break
        pids.add(pid)
    return pids


def find_servers(data_home: Path, proc_root: Path) -> tuple[list[int], int]:
    target = data_home.resolve()
    skip = _ancestor_pids(proc_root)
    found, unreadable = [], 0
    try:
        entries = sorted(p for p in proc_root.iterdir() if p.name.isdigit())
    except OSError:
        return [], -1
    for entry in entries:
        if int(entry.name) in skip:
            continue
        try:
            raw = (entry / "environ").read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            unreadable += 1
            continue
        for item in raw.split(b"\0"):
            if item.startswith(SERVER_ENV.encode() + b"="):
                value = item.split(b"=", 1)[1].decode("utf-8", "replace")
                try:
                    same = Path(value).expanduser().resolve() == target
                except OSError:
                    same = False
                if same:
                    found.append(int(entry.name))
                break
    return found, unreadable


def _season_dirs(home: Path, tree: str, year: int) -> Path:
    return home / tree / str(year)


def plan_renames(home: Path, years) -> list[dict]:
    rows = []
    claimed = set()
    for year in years:
        for tree in TREES:
            season = _season_dirs(home, tree, year)
            if not season.is_dir():
                continue
            for child in sorted(season.iterdir()):
                if child.is_symlink() or not child.is_dir():
                    continue
                row = {"tree": tree, "year": year, "name": child.name, "target": None, "status": None, "note": ""}
                parsed = eks.parse_cache_key(child.name)
                if parsed is None:
                    row["status"] = "SKIP"
                    row["note"] = "undated folder, not a date key"
                elif not parsed["legacy"]:
                    row["status"] = "OK"
                    row["note"] = "already location_date"
                else:
                    target = eks.build_cache_key(parsed["location"], parsed["date"])
                    row["target"] = target
                    destination = season / target
                    if destination.exists() or destination.is_symlink():
                        row["status"] = "COLLISION"
                        row["note"] = "target exists, left untouched"
                    elif (tree, year, target) in claimed:
                        row["status"] = "COLLISION"
                        row["note"] = "another folder in this run maps to the same target"
                    else:
                        claimed.add((tree, year, target))
                        row["status"] = "RENAME"
                rows.append(row)
    return rows


def _read_register(home: Path, year: int):
    path = eks.register_path(home / "cache", year)
    if not path.is_file():
        return None, None, None
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return path, raw, "register is not valid JSON, left untouched"
    if not isinstance(data, dict) or not isinstance(data.get("events"), dict):
        return path, raw, "register has no events object, left untouched"
    return path, raw, data


def plan_register(home: Path, years, rows: list[dict]) -> list[dict]:
    plans = []
    for year in years:
        path, raw, data = _read_register(home, year)
        if path is None:
            continue
        if isinstance(data, str):
            plans.append({"year": year, "path": path, "raw": raw, "note": data, "changes": {}, "data": None})
            continue
        renamed = {r["name"] for r in rows if r["tree"] == "cache" and r["year"] == year and r["status"] == "RENAME"}
        changes = {}
        for key in data["events"]:
            parsed = eks.parse_cache_key(key)
            if parsed is None or not parsed["legacy"]:
                continue
            new = eks.build_cache_key(parsed["location"], parsed["date"])
            season = _season_dirs(home, "cache", year)
            ready = key in renamed or (not (season / key).exists() and (season / new).is_dir())
            if new in data["events"] or new in changes.values() or not ready:
                changes[key] = None
            else:
                changes[key] = new
        plans.append({"year": year, "path": path, "raw": raw, "note": "", "changes": changes, "data": data,
                      "mtime_ns": path.stat().st_mtime_ns})
    return plans


def _rebuilt_register(data: dict, changes: dict) -> dict:
    events = {}
    for key, entry in data["events"].items():
        new = changes.get(key)
        if new is None:
            events[key] = entry
            continue
        updated = dict(entry)
        updated["folder"] = new
        updated["legacy_shape"] = False
        events[new] = updated
    out = dict(data)
    out["events"] = events
    return out


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _print_table(rows: list[dict], plans: list[dict]) -> None:
    header = ("STATUS", "TREE", "YEAR", "FROM", "TO", "NOTE")
    table = [header]
    for r in rows:
        table.append((r["status"], r["tree"], str(r["year"]), r["name"], r["target"] or "-", r["note"]))
    for plan in plans:
        if plan["note"]:
            table.append(("REGISTER-SKIP", "register", str(plan["year"]), eks.REGISTER_FILE, "-", plan["note"]))
        for old, new in plan["changes"].items():
            if new is None:
                table.append(("REGISTER-SKIP", "register", str(plan["year"]), old, "-",
                              "entry left as is (target exists, or folder not renamed)"))
            else:
                table.append(("REGISTER", "register", str(plan["year"]), old, new, "entry key and folder field"))
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    for row in table:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())


def _manifest_path(home: Path, given) -> Path:
    if given:
        return Path(given)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return home / f"event_folder_migration_{stamp}.json"


def _save_manifest(path: Path, manifest: dict) -> None:
    _write_json_atomic(path, manifest)


def apply_plan(home: Path, years, rows, plans, manifest_path: Path) -> int:
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "tool": "migrate_event_folder_names",
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_home": str(home),
        "years": list(years),
        "operations": [],
    }
    failed = False
    try:
        for row in rows:
            if row["status"] != "RENAME":
                continue
            season = _season_dirs(home, row["tree"], row["year"])
            source, destination = season / row["name"], season / row["target"]
            if destination.exists():
                row["status"], row["note"] = "COLLISION", "target appeared during the run, left untouched"
                continue
            os.rename(source, destination)
            manifest["operations"].append({
                "type": "rename", "tree": row["tree"], "year": row["year"],
                "from": str(source.relative_to(home)), "to": str(destination.relative_to(home)),
            })
            _save_manifest(manifest_path, manifest)
        for plan in plans:
            changes = {k: v for k, v in plan["changes"].items() if v}
            if not changes:
                continue
            rebuilt = _rebuilt_register(plan["data"], changes)
            eks.save_register(home / "cache", plan["year"], rebuilt)
            after = plan["path"].read_bytes()
            manifest["operations"].append({
                "type": "register", "year": plan["year"], "path": str(plan["path"].relative_to(home)),
                "before": base64.b64encode(plan["raw"]).decode("ascii"), "before_sha256": _sha(plan["raw"]),
                "before_mtime_ns": plan["mtime_ns"],
                "after_sha256": _sha(after), "after": base64.b64encode(after).decode("ascii"),
                "renamed_keys": changes,
            })
            _save_manifest(manifest_path, manifest)
    except OSError as exc:
        print(f"ERROR: {exc}; manifest of the completed operations is at {manifest_path}")
        failed = True
    return 1 if failed else 0


def undo(home: Path, manifest_path: Path) -> int:
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, ValueError) as exc:
        print(f"ERROR: cannot read manifest: {exc}")
        return 1
    if manifest.get("schema") != MANIFEST_SCHEMA or not isinstance(manifest.get("operations"), list):
        print("ERROR: not a manifest this tool wrote")
        return 1
    ops = list(reversed(manifest["operations"]))
    problems = []
    for op in ops:
        if op["type"] == "rename":
            if not (home / op["to"]).is_dir():
                problems.append(f"missing: {op['to']}")
            if (home / op["from"]).exists():
                problems.append(f"already exists: {op['from']}")
        elif op["type"] == "register":
            path = home / op["path"]
            if not path.is_file() or _sha(path.read_bytes()) != op["after_sha256"]:
                problems.append(f"register changed since the migration: {op['path']}")
        else:
            problems.append(f"unknown operation type {op.get('type')!r}")
    if problems:
        print("UNDO REFUSED, nothing changed:")
        for problem in problems:
            print(f"  {problem}")
        return 2
    for op in ops:
        if op["type"] == "rename":
            os.rename(home / op["to"], home / op["from"])
            print(f"UNDO  {op['tree']:8} {op['to']} -> {op['from']}")
        else:
            _write_bytes_atomic(home / op["path"], base64.b64decode(op["before"]))
            if "before_mtime_ns" in op:
                os.utime(home / op["path"], ns=(op["before_mtime_ns"], op["before_mtime_ns"]))
            print(f"UNDO  register {op['path']} restored")
    print(f"undone {len(ops)} operations from {manifest_path}")
    return 0


def _server_report(home: Path, proc_root: Path) -> tuple[bool, str]:
    servers, unreadable = find_servers(home, proc_root)
    if servers:
        return True, f"server check: REFUSED, process(es) {', '.join(map(str, servers))} have {SERVER_ENV} set to this data home"
    note = "server check: no process with this data home in its environment"
    if unreadable == -1:
        note = f"server check: UNCHECKED, cannot read {proc_root}"
    elif unreadable:
        note += f" ({unreadable} processes unreadable, unchecked)"
    note += "; servers in other containers or hosts, or using a cacheDir override, are not detected"
    return False, note


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Rename cache and analysis event folders from date_location to location_date. "
                    "Dry run unless --apply. --undo restores from a manifest.")
    parser.add_argument("data_home", help="data home containing cache/ and analysis/ (required, no default)")
    parser.add_argument("--year", nargs="+", type=int, help="season year(s) to process")
    parser.add_argument("--apply", action="store_true", help="perform the renames (default is a dry run)")
    parser.add_argument("--undo", metavar="MANIFEST", help="restore exactly what a manifest recorded")
    parser.add_argument("--manifest", help="where --apply writes its manifest (default: inside the data home)")
    parser.add_argument("--proc-root", default="/proc", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    home = Path(args.data_home)
    if not home.is_dir():
        print(f"ERROR: data home does not exist: {home}")
        return 1
    if args.undo and args.apply:
        parser.error("--undo and --apply are exclusive")
    if not args.undo and not args.year:
        parser.error("--year is required")

    blocked, report = _server_report(home, Path(args.proc_root))
    print(report)

    if args.undo:
        if blocked:
            return 3
        return undo(home, Path(args.undo))

    years = sorted(set(args.year))
    rows = plan_renames(home, years)
    plans = plan_register(home, years, rows)
    _print_table(rows, plans)
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("RENAME", "COLLISION", "SKIP", "OK")}
    print(f"summary: {counts['RENAME']} to rename, {counts['COLLISION']} collisions, "
          f"{counts['SKIP']} undated skipped, {counts['OK']} already location_date")

    if not args.apply:
        print("dry run: nothing was changed (use --apply to perform the renames)")
        return 0
    if blocked:
        return 3
    pending = counts["RENAME"] or any(v for p in plans for v in p["changes"].values())
    if not pending:
        print("nothing to do")
        return 2 if counts["COLLISION"] else 0
    manifest_path = _manifest_path(home, args.manifest)
    if manifest_path.exists():
        print(f"ERROR: manifest already exists: {manifest_path}")
        return 1
    code = apply_plan(home, years, rows, plans, manifest_path)
    print(f"manifest: {manifest_path}")
    if code == 0 and any(r["status"] == "COLLISION" for r in rows):
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
