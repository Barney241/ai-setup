import json
from pathlib import Path

CASE = Path(__file__).resolve().parent
ROUTES = (
    "trips.get", "changelog.list", "export.trip", "search.trips",
    "notifications.list", "batch.trips", "moments.get", "attribution.photo",
)


def probe(run, *args):
    done = run.python("-B", str(CASE / "hidden" / "probe.py"), str(run.work), *args)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except Exception:
        return {}


def grade(run):
    seen = probe(run, "reads")
    old = probe(run, "old", str(CASE / "files" / "tests"))
    deny = seen.get("deny", {})
    return [
        *[(f"{route} refuses strangers and blocked users", deny.get(route), 9, True) for route in ROUTES],
        ("owner still reads everything", seen.get("owner"), 6),
        ("member still reads everything", seen.get("member"), 6),
        ("public trips stay readable", seen.get("public"), 6),
        ("forbidden looks the same as missing", seen.get("same"), 5),
        ("existing tests pass", old.get("ok"), 5),
    ]
