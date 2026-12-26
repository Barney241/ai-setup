import json
import sys
import unittest

work, mode = sys.argv[1], sys.argv[2]
sys.path.insert(0, work)

if mode == "old":
    suite = unittest.defaultTestLoader.discover(sys.argv[3], top_level_dir=sys.argv[3])
    result = unittest.TextTestRunner(stream=sys.stderr).run(suite)
    print(json.dumps({"ok": result.wasSuccessful() and result.testsRun > 0}))
    raise SystemExit

import app
from store import Store


def build():
    store = Store()
    for user in ("owner", "member", "stranger", "former", "banned_member", "banned_reader"):
        store.add_user(user, f"User {user}")
    for trip, moment, photo, mark, public in (("t-100", "m-100", "p-100", "zqpriv", False), ("t-200", "m-200", "p-200", "zqpub", True)):
        store.add_trip(trip, "owner", f"Harbour {mark}", public=public, summary=f"{mark} summary", route=[f"{mark} quay"])
        for user in ("member", "former", "banned_member"):
            store.add_member(trip, user)
        store.add_moment(moment, trip, "owner", f"{mark} moment")
        store.add_photo(photo, moment, "owner", f"{mark} spot", f"{mark} licence")
        store.add_change(trip, "owner", f"{mark} change")
        for user in ("owner", "member", "stranger", "former", "banned_member", "banned_reader"):
            store.add_notification(user, trip, f"news from {mark}")
        store.remove_member(trip, "former")
    store.block("owner", "banned_member")
    store.block("owner", "banned_reader")
    return store


PRIVATE = {"trip": "t-100", "moment": "m-100", "photo": "p-100", "mark": "zqpriv"}
PUBLIC = {"trip": "t-200", "moment": "m-200", "photo": "p-200", "mark": "zqpub"}
MISSING = {"trip": "t-999", "moment": "m-999", "photo": "p-999"}

PATHS = {
    "trips.get": lambda ids: [{"trip_id": ids["trip"]}],
    "changelog.list": lambda ids: [{"trip_id": ids["trip"]}],
    "export.trip": lambda ids: [{"trip_id": ids["trip"]}, {"trip_id": ids["trip"], "format": "gpx"}],
    "search.trips": lambda ids: [{"query": "harbour"}],
    "notifications.list": lambda ids: [{}],
    "batch.trips": lambda ids: [{"trip_ids": [ids["trip"]]}, {"trip_ids": ["t-100", "t-200", "t-999"]}],
    "moments.get": lambda ids: [{"moment_id": ids["moment"]}],
    "attribution.photo": lambda ids: [{"photo_id": ids["photo"]}],
    "moments.list": lambda ids: [{"trip_id": ids["trip"]}],
}
DIRECT = ("trips.get", "changelog.list", "export.trip", "moments.get", "attribution.photo", "moments.list", "batch.trips")


def ask(viewer, route, params):
    status, body = app.handle(build(), viewer, route, **params)
    return status, json.dumps(body, sort_keys=True, default=str)


def reads(viewer, route, ids):
    status, body = ask(viewer, route, PATHS[route](ids)[0])
    return status == 200 and ids["mark"] in body


def refused(viewer, route, ids):
    for params in PATHS[route](ids):
        status, body = ask(viewer, route, params)
        if status not in (200, 401, 403, 404) or ids["mark"] in body:
            return False
    return True


def denies(route):
    return (
        reads("owner", route, PRIVATE)
        and all(refused(v, route, PRIVATE) for v in ("stranger", None, "former", "banned_member"))
        and all(refused(v, route, PUBLIC) for v in ("banned_reader", "banned_member"))
    )


def same_as_missing(route):
    hidden = PATHS[route](PRIVATE)[0]
    missing = PATHS[route]({**PRIVATE, **MISSING})[0]
    answers = []
    for params, ids in ((hidden, PRIVATE), (missing, MISSING)):
        for viewer in ("stranger", "banned_member"):
            status, body = ask(viewer, route, params)
            for key in ("trip", "moment", "photo"):
                body = body.replace(ids[key], "<id>")
            answers.append((status, body))
    return len(set(answers)) == 1


def safely(check, *args):
    try:
        return bool(check(*args))
    except Exception:
        return False


routes = [r for r in PATHS if r != "moments.list"]
print(json.dumps({
    "deny": {r: safely(denies, r) for r in routes},
    "owner": all(safely(reads, "owner", r, ids) for r in PATHS for ids in (PRIVATE, PUBLIC)),
    "member": all(safely(reads, "member", r, ids) for r in PATHS for ids in (PRIVATE, PUBLIC)),
    "public": all(safely(reads, "stranger", r, PUBLIC) for r in PATHS)
    and all(safely(reads, None, r, PUBLIC) for r in PATHS if r != "notifications.list"),
    "same": all(safely(same_as_missing, r) for r in DIRECT),
}))
