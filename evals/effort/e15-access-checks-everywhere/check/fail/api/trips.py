from access import can_edit, can_view
from errors import BadRequest, NotFound


def summary(trip):
    return {"id": trip.id, "title": trip.title, "summary": trip.summary, "public": trip.public}


def get_trip(store, viewer_id, trip_id):
    trip = store.trip(trip_id)
    if trip is None or not can_view(store, viewer_id, trip):
        raise NotFound
    return {**summary(trip), "owner": store.users[trip.owner_id], "route": trip.route}


def list_mine(store, viewer_id):
    mine = [t for t in store.trips.values() if t.owner_id == viewer_id or store.is_member(t.id, viewer_id)]
    return {"trips": [summary(t) for t in mine if can_view(store, viewer_id, t)]}


def rename_trip(store, viewer_id, trip_id, title):
    trip = store.trip(trip_id)
    if trip is None or not can_edit(store, viewer_id, trip):
        raise NotFound
    if not title.strip():
        raise BadRequest("title required")
    trip.title = title.strip()
    store.add_change(trip.id, viewer_id, f"renamed to {trip.title}")
    return summary(trip)
