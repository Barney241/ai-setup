from errors import NotFound


def photo_credit(store, viewer_id, photo_id):
    photo = store.photos.get(photo_id)
    if photo is None:
        raise NotFound
    trip = store.trip(store.moments[photo.moment_id].trip_id)
    return {
        "credit": store.users[photo.author_id],
        "license": photo.license,
        "place": photo.place,
        "trip_title": trip.title,
    }
