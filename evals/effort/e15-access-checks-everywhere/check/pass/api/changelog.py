from api.guard import viewable
from errors import NotFound


def list_changes(store, viewer_id, trip_id, limit=20):
    viewable(store, viewer_id, trip_id)
    changes = [c for c in store.changes if c["trip_id"] == trip_id]
    return {"changes": [{"by": store.users[c["actor_id"]], "text": c["text"]} for c in changes[-limit:]]}
