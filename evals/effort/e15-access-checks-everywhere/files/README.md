# trips

The read and write API of a trip journal. Every request goes through `app.handle(store, viewer_id, route, **params)`,
which returns `(status, body)`. `viewer_id` is `None` for visitors who are not signed in.

    python -m unittest discover -s tests
