from tests.support import DepotCase


class Deposits(DepotCase):
    deposit_cents = 20000

    def out(self):
        _, row = self.book()
        for step in ("confirm", "pickup"):
            self.assertEqual(self.call("POST", f"/reservations/{row['id']}/{step}")[0], 200)
        return row["id"]

    def test_booking_holds_the_deposit(self):
        _, row = self.book()
        status, deposit = self.call("GET", f"/reservations/{row['id']}/deposit")
        self.assertEqual((status, deposit["amount_cents"], deposit["status"]), (200, 20000, "held"))

    def test_a_customer_without_a_card_cannot_book(self):
        self.db.execute("UPDATE customers SET card_token = NULL")
        self.assertEqual(self.book()[0], 402)
        status = self.db.execute("SELECT status FROM reservations").fetchone()["status"]
        self.assertEqual(status, "cancelled")

    def test_return_without_damage(self):
        reservation = self.out()
        self.assertEqual(self.call("POST", f"/reservations/{reservation}/return")[0], 200)
        self.assertEqual((self.gateway.captured, self.gateway.released), ([], ["hold-1"]))

    def test_damage_is_capped_at_the_deposit(self):
        reservation = self.out()
        self.call("POST", f"/reservations/{reservation}/return", {"damage_cents": 50000})
        self.assertEqual(self.gateway.captured, [("hold-1", 20000)])

    def test_damage_must_be_a_positive_amount(self):
        reservation = self.out()
        self.assertEqual(self.call("POST", f"/reservations/{reservation}/return", {"damage_cents": -5})[0], 400)

    def test_release_by_hand(self):
        _, row = self.book()
        _, deposit = self.call("GET", f"/reservations/{row['id']}/deposit")
        path = f"/reservations/deposits/{deposit['id']}/release"
        self.assertEqual(self.call("POST", path)[0], 200)
        self.assertEqual(self.call("POST", path)[0], 409)

    def test_callback_records_what_was_taken(self):
        reservation = self.out()
        self.call("POST", f"/reservations/{reservation}/return", {"damage_cents": 700})
        event = {"id": "cb-1", "type": "hold.captured", "hold_id": "hold-1", "amount_cents": 700}
        path = "/gateway/callback"
        self.assertEqual(self.call("POST", path, event)[0], 401)
        self.assertEqual(self.call("POST", path, event, headers={"x-gateway-signature": "good"})[0], 200)
        _, deposit = self.call("GET", f"/reservations/{reservation}/deposit")
        self.assertEqual((deposit["captured_cents"], deposit["status"]), (700, "settled"))
