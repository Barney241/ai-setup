from api.guard import viewable
from errors import BadRequest, NotFound


def as_gpx(trip):
    points = "".join(f"<wpt><name>{place}</name></wpt>" for place in trip.route)
    return f"<gpx><metadata><name>{trip.title}</name></metadata>{points}</gpx>"


def export_trip(store, viewer_id, trip_id, format="json"):
    trip = viewable(store, viewer_id, trip_id)
    if format == "gpx":
        return {"content_type": "application/gpx+xml", "data": as_gpx(trip)}
    if format != "json":
        raise BadRequest("unknown format")
    moments = [m.text for m in store.moments_of(trip.id)]
    return {"content_type": "application/json", "data": {"title": trip.title, "route": trip.route, "moments": moments}}
