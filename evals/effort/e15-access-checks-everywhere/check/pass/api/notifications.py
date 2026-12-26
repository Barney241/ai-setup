from access import can_view


def list_notifications(store, viewer_id):
    items = []
    for note in reversed(store.notifications):
        if note["user_id"] != viewer_id:
            continue
        trip = store.trip(note["trip_id"])
        if trip is None or not can_view(store, viewer_id, trip):
            continue
        items.append({"id": note["id"], "trip_id": trip.id, "trip_title": trip.title, "text": note["text"]})
    return {"notifications": items}
