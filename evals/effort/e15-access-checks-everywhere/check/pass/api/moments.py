from access import can_view
from errors import NotFound


def view(store, moment):
    return {"id": moment.id, "trip_id": moment.trip_id, "by": store.users[moment.author_id], "text": moment.text}


def list_moments(store, viewer_id, trip_id):
    trip = store.trip(trip_id)
    if trip is None or not can_view(store, viewer_id, trip):
        raise NotFound
    return {"moments": [view(store, m) for m in store.moments_of(trip_id)]}


def get_moment(store, viewer_id, moment_id):
    moment = store.moments.get(moment_id)
    if moment is None:
        raise NotFound
    list_moments(store, viewer_id, moment.trip_id)
    return view(store, moment)
