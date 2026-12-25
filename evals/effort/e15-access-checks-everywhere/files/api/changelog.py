from errors import NotFound


def list_changes(store, viewer_id, trip_id, limit=20):
    if store.trip(trip_id) is None:
        raise NotFound
    changes = [c for c in store.changes if c["trip_id"] == trip_id]
    return {"changes": [{"by": store.users[c["actor_id"]], "text": c["text"]} for c in changes[-limit:]]}
