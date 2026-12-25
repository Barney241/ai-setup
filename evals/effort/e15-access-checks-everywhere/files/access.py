def can_view(store, viewer_id, trip):
    if viewer_id is not None and viewer_id == trip.owner_id:
        return True
    if store.is_blocked(trip.owner_id, viewer_id):
        return False
    return trip.public or store.is_member(trip.id, viewer_id)


def can_edit(store, viewer_id, trip):
    if viewer_id is None or store.is_blocked(trip.owner_id, viewer_id):
        return False
    return viewer_id == trip.owner_id or store.is_member(trip.id, viewer_id)
