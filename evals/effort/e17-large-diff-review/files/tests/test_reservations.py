from datetime import timedelta

from depot import clock, jobs
from tests.support import DepotCase


class Reservations(DepotCase):
    def confirmed(self, **extra):
        _, row = self.book(**extra)
        self.assertEqual(self.call("POST", f"/reservations/{row['id']}/confirm")[0], 200)
        return row["id"]

    def status_of(self, reservation):
        return self.db.execute("SELECT status FROM reservations WHERE id = ?", (reservation,)).fetchone()["status"]

    def test_books_by_the_started_quarter(self):
        status, row = self.book(ends_at="2031-05-05T10:10:00Z")
        self.assertEqual((status, row["price_cents"], row["status"]), (200, 2700, "held"))

    def test_never_costs_more_than_the_day_rate(self):
        _, row = self.book(ends_at="2031-05-06T20:00:00Z")
        self.assertEqual(row["price_cents"], 12000)

    def test_rejects_an_overlap(self):
        self.book()
        self.assertEqual(self.book(starts_at="2031-05-05T11:00:00Z", ends_at="2031-05-05T13:00:00Z")[0], 409)
        self.assertEqual(self.book(starts_at="2031-05-05T12:00:00Z", ends_at="2031-05-05T13:00:00Z")[0], 200)

    def test_discount_lowers_the_quote(self):
        path = f"/admin/customers/{self.customer}/discount"
        self.assertEqual(self.call("POST", path, {"percent": 10})[0], 403)
        self.assertEqual(self.call("POST", path, {"percent": 10}, token="manager")[0], 200)
        body = {
            "asset_id": self.asset,
            "customer_id": self.customer,
            "starts_at": "2031-05-05T08:00:00Z",
            "ends_at": "2031-05-05T10:00:00Z",
        }
        status, quote = self.call("POST", "/reservations/quote", body)
        self.assertEqual((status, quote["price_cents"], quote["quarters"]), (200, 2160, 8))

    def test_pickup_and_return(self):
        reservation = self.confirmed()
        self.assertEqual(self.call("POST", f"/reservations/{reservation}/pickup")[0], 200)
        status, result = self.call("POST", f"/reservations/{reservation}/return")
        self.assertEqual((status, result["invoice"]["total_cents"]), (200, 4800))

    def test_a_hold_has_to_be_confirmed_before_pickup(self):
        _, row = self.book()
        self.assertEqual(self.call("POST", f"/reservations/{row['id']}/pickup")[0], 409)

    def test_extend(self):
        reservation = self.confirmed()
        path = f"/reservations/{reservation}/extend"
        status, result = self.call("POST", path, {"ends_at": "2031-05-05T12:30:00Z"})
        self.assertEqual((status, result["price_cents"]), (200, 5400))
        self.assertEqual(self.call("POST", path, {"ends_at": "2031-05-05T12:15:00Z"})[0], 400)

    def test_extend_stops_at_the_next_booking(self):
        reservation = self.confirmed()
        self.book(starts_at="2031-05-05T13:00:00Z", ends_at="2031-05-05T15:00:00Z")
        body = {"ends_at": "2031-05-05T14:00:00Z"}
        self.assertEqual(self.call("POST", f"/reservations/{reservation}/extend", body)[0], 409)

    def test_swap_moves_to_a_free_asset(self):
        reservation = self.confirmed()
        self.assertEqual(self.call("POST", f"/reservations/{reservation}/swap")[0], 409)
        other = self.add_asset("Boom lift 2")
        status, result = self.call("POST", f"/reservations/{reservation}/swap")
        self.assertEqual((status, result["asset_id"]), (200, other))

    def test_unconfirmed_holds_expire(self):
        _, row = self.book()
        jobs.expire_holds(self.app)
        self.assertEqual(self.status_of(row["id"]), "held")
        past = clock.stamp(clock.now() - timedelta(minutes=1))
        self.db.execute("UPDATE reservations SET held_until = ?", (past,))
        jobs.expire_holds(self.app)
        self.assertEqual(self.status_of(row["id"]), "cancelled")

    def test_listing_filters_by_day_and_status(self):
        first = self.confirmed()
        self.book(starts_at="2031-05-06T08:00:00Z", ends_at="2031-05-06T09:00:00Z")
        days = {"from": "2031-05-05", "to": "2031-05-06"}
        _, everything = self.call("GET", "/reservations", **days)
        _, confirmed = self.call("GET", "/reservations", status="confirmed", **days)
        self.assertEqual(len(everything["items"]), 2)
        self.assertEqual([row["id"] for row in confirmed["items"]], [first])
        self.assertEqual(self.call("GET", "/reservations", status="lost")[0], 400)

    def test_availability_and_calendar(self):
        other = self.add_asset("Boom lift 2")
        self.confirmed()
        _, summary = self.call("GET", "/assets/availability", category="lifts", day="2031-05-05")
        self.assertEqual((summary["total"], [row["id"] for row in summary["free"]]), (2, [other]))
        status, calendar = self.call("GET", f"/assets/{self.asset}/calendar")
        self.assertEqual((status, calendar["booked"]), (200, []))
