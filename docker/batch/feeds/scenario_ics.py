import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def run(tree, scenario, fixtures_root, data_home):
    from feeds import ics_server
    tree, fixtures_root, data_home = (os.path.abspath(p) for p in (tree, fixtures_root, data_home))
    os.makedirs(data_home, exist_ok=True)
    os.environ["F1UNLEASHED_DATA_HOME"] = data_home
    sys.path.insert(0, tree)
    os.chdir(tree)
    dead = ics_server.free_port()
    with ics_server.IcsServer(os.path.join(fixtures_root, "ics")) as server:
        url = ics_server.url_for(scenario["ics_mode"], server.port, dead)
        with open(os.path.join(data_home, "settings.json"), "w") as f:
            json.dump({"endpoints": {"f1CalendarIcsUrl": url}}, f)
        from app.services import calendar_service
        year = scenario["year"]
        actual = {"mode": scenario["ics_mode"], "url": url}
        try:
            store, changed = calendar_service.refresh_store(year)
            events = store["events"]
            actual.update({
                "outcome": "ok", "exception": None, "message": None,
                "events": sorted(e.get("event_name") for e in events),
                "sessions": sorted("%s|%s|%s" % (x.get("event_name"), x.get("session_type"), x.get("start_utc"))
                                   for e in events for x in e.get("sessions", [])),
                "changed_keys": sorted(changed),
            })
        except Exception as e:
            actual.update({"outcome": "raised", "exception": type(e).__name__, "message": str(e),
                           "events": None, "sessions": None, "changed_keys": None})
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
