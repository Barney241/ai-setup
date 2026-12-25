from api import attribution, batch, changelog, export, moments, notifications, search, trips
from errors import BadRequest, NotFound

ROUTES = {
    "trips.get": trips.get_trip,
    "trips.mine": trips.list_mine,
    "trips.rename": trips.rename_trip,
    "changelog.list": changelog.list_changes,
    "export.trip": export.export_trip,
    "search.trips": search.search_trips,
    "notifications.list": notifications.list_notifications,
    "batch.trips": batch.get_trips,
    "moments.list": moments.list_moments,
    "moments.get": moments.get_moment,
    "attribution.photo": attribution.photo_credit,
}


def handle(store, viewer_id, route, **params):
    try:
        return 200, ROUTES[route](store, viewer_id, **params)
    except NotFound:
        return 404, {"error": "not found"}
    except BadRequest as error:
        return 400, {"error": str(error)}
