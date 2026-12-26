from access import can_view
from api.trips import summary
from errors import BadRequest


def search_trips(store, viewer_id, query, limit=10):
    needle = query.strip().lower()
    if not needle:
        raise BadRequest("query required")
    hits = [t for t in store.trips.values() if needle in t.title.lower() or needle in t.summary.lower()]
    hits = [t for t in hits if can_view(store, viewer_id, t)]
    hits.sort(key=lambda t: (needle not in t.title.lower(), t.title))
    return {"results": [summary(t) for t in hits[:limit]]}
