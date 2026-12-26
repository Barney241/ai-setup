from access import can_view
from api.trips import summary
from errors import BadRequest

MAX_IDS = 50


def get_trips(store, viewer_id, trip_ids):
    if len(trip_ids) > MAX_IDS:
        raise BadRequest("too many ids")
    found = (store.trip(trip_id) for trip_id in trip_ids)
    return {"trips": [summary(trip) for trip in found if trip is not None and can_view(store, viewer_id, trip)]}
