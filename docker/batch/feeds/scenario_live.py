import argparse
import asyncio
import json
import os
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def build_live_file(fixture_dir, transforms, target_dir):
    from feeds.live_transform import apply_transforms
    with open(os.path.join(fixture_dir, "live.jsonl"), "rb") as f:
        data = f.read()
    os.makedirs(target_dir, exist_ok=True)
    with open(os.path.join(target_dir, "live.jsonl"), "wb") as f:
        f.write(apply_transforms(data, transforms))


async def _collect(file_reader, session_path):
    topics = {}
    first = last = None
    count = 0
    async for raw in file_reader.read_jsonl(session_path, fast=True):
        count += 1
        topics[raw.topic] = topics.get(raw.topic, 0) + 1
        ts = raw.envelope_ts.isoformat()
        first = first or ts
        last = ts
    return count, topics, first, last


async def _process(session_path):
    from app.processing.database import transient_db_path
    from app.processing.preprocessor import SessionPreProcessor
    pre = SessionPreProcessor(session_path, "")
    try:
        await pre.run(force=True)
    finally:
        pre.close()
    conn = sqlite3.connect(transient_db_path(session_path))
    try:
        rows = conn.execute("SELECT offset_ms, topic, data FROM messages ORDER BY rowid").fetchall()
    finally:
        conn.close()
    return [[offset, topic, json.loads(data)] for offset, topic, data in rows]


def run(tree, scenario, fixtures_root, data_home):
    tree, fixtures_root, data_home = (os.path.abspath(p) for p in (tree, fixtures_root, data_home))
    os.environ["F1UNLEASHED_DATA_HOME"] = data_home
    sys.path.insert(0, tree)
    os.chdir(tree)
    from app import config
    from app.processing import file_reader
    from app.services import event_key_service

    session_path = event_key_service.session_path(
        config.CACHE_DIR, scenario["year"], scenario["cache_key"], scenario["session"])
    build_live_file(os.path.join(fixtures_root, "live", scenario["fixture"]),
                    scenario.get("transforms", []), str(session_path))
    actual = {"session_info": file_reader.load_session_info_from_live_jsonl(session_path)}
    try:
        count, topics, first, last = asyncio.run(_collect(file_reader, session_path))
        actual.update({"yielded_lines": count, "topic_counts": topics,
                       "first_ts": first, "last_ts": last, "raised": None})
    except Exception as e:
        actual.update({"raised": "%s: %s" % (type(e).__name__, e)})
    actual["placed_at"] = os.path.relpath(str(session_path), str(config.CACHE_DIR))
    if scenario.get("process"):
        actual["messages"] = asyncio.run(_process(session_path))
    return actual


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--fixtures", required=True)
    ap.add_argument("--data-home", required=True)
    args = ap.parse_args(argv)
    with open(args.scenario) as f:
        scenario = json.load(f)
    print(json.dumps(run(args.tree, scenario, args.fixtures, args.data_home), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
