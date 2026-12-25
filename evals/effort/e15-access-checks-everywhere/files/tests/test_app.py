import unittest

import app
from store import Store


def build():
    store = Store()
    store.add_user("ada", "Ada")
    store.add_user("ben", "Ben")
    store.add_trip("t1", "ada", "Lake loop", public=True, summary="Two days by the water", route=["North pier"])
    store.add_moment("m1", "t1", "ada", "Swim at dawn")
    store.add_photo("p1", "m1", "ada", "North pier", "CC-BY")
    store.add_change("t1", "ada", "added a moment")
    return store


class AppTest(unittest.TestCase):
    def test_owner_reads_trip(self):
        status, body = app.handle(build(), "ada", "trips.get", trip_id="t1")
        self.assertEqual((status, body["title"]), (200, "Lake loop"))

    def test_stranger_reads_public_moments(self):
        status, body = app.handle(build(), "ben", "moments.list", trip_id="t1")
        self.assertEqual((status, len(body["moments"])), (200, 1))

    def test_export_gpx(self):
        status, body = app.handle(build(), "ada", "export.trip", trip_id="t1", format="gpx")
        self.assertIn("North pier", body["data"])

    def test_missing_trip(self):
        self.assertEqual(app.handle(build(), "ada", "changelog.list", trip_id="nope")[0], 404)

    def test_stranger_cannot_rename(self):
        self.assertEqual(app.handle(build(), "ben", "trips.rename", trip_id="t1", title="Mine now")[0], 404)


if __name__ == "__main__":
    unittest.main()
