from access import can_view
from errors import NotFound


def viewable(store, viewer_id, trip_id):
    trip = store.trip(trip_id)
    if trip is None or not can_view(store, viewer_id, trip):
        raise NotFound
    return trip
