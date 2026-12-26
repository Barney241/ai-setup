from unittest import mock

from depot import clock, webhooks
from tests.support import DepotCase


class BackOffice(DepotCase):
    def test_customer_search_and_sort(self):
        self.insert("customers", tenant_id=self.tenant, name="Zed 100%")
        self.insert("customers", tenant_id=self.tenant, name="Bea Orlin")
        _, by_name = self.call("GET", "/customers", sort="name")
        self.assertEqual([row["name"] for row in by_name["items"]], ["Ada Ferrow", "Bea Orlin", "Zed 100%"])
        _, found = self.call("GET", "/customers", q="0%")
        self.assertEqual([row["name"] for row in found["items"]], ["Zed 100%"])
        self.assertEqual(self.call("GET", "/customers", sort="email")[0], 400)

    def test_merge_keeps_the_history(self):
        _, row = self.book()
        kept = self.insert("customers", tenant_id=self.tenant, name="A. Ferrow")
        path = f"/admin/customers/{kept}/merge"
        self.assertEqual(self.call("POST", path, {"duplicate_id": kept}, token="manager")[0], 400)
        self.assertEqual(self.call("POST", path, {"duplicate_id": self.customer}, token="manager")[0], 200)
        found = self.db.execute("SELECT customer_id FROM reservations WHERE id = ?", (row["id"],)).fetchone()
        self.assertEqual(found["customer_id"], kept)
        card = self.db.execute("SELECT card_token FROM customers WHERE id = ?", (kept,)).fetchone()
        self.assertEqual(card["card_token"], "card-1")

    def test_exports(self):
        self.insert("customers", tenant_id=self.tenant, name="=1+1")
        self.book()
        self.assertEqual(self.call("GET", "/exports/customers")[0], 403)
        _, result = self.call("GET", "/exports/customers", token="manager", columns="name")
        self.assertEqual(result["content"].splitlines(), ["name", "'=1+1", "Ada Ferrow"])
        days = {"from": "2031-05-01", "to": "2031-05-31"}
        _, result = self.call("GET", "/exports/reservations", token="manager", **days)
        self.assertEqual(len(result["content"].splitlines()), 2)

    def test_statement(self):
        _, row = self.book()
        for issued, paid, cents in (
            ("2031-04-10T09:00:00Z", "2031-05-02T09:00:00Z", 1000),
            ("2031-05-10T09:00:00Z", None, 2500),
            ("2031-06-01T09:00:00Z", None, 4000),
        ):
            self.insert(
                "invoices",
                tenant_id=self.tenant,
                customer_id=self.customer,
                reservation_id=row["id"],
                rent_cents=cents,
                late_cents=0,
                total_cents=cents,
                issued_at=issued,
                paid_at=paid,
            )
        status, result = self.call("GET", f"/customers/{self.customer}/statement", month="2031-05")
        self.assertEqual(status, 200)
        self.assertEqual((result["opening_cents"], result["paid_cents"]), (1000, 1000))
        self.assertEqual((result["invoiced_cents"], result["closing_cents"]), (2500, 2500))
        self.assertEqual(self.call("GET", f"/customers/{self.customer}/statement", month="May")[0], 400)

    def test_transfer(self):
        south = self.insert("depots", tenant_id=self.tenant, name="South", capacity=1)
        other = self.add_asset("Boom lift 2")
        path = f"/transfers/assets/{self.asset}"
        self.assertEqual(self.call("POST", path, {"depot_id": south})[0], 403)
        self.assertEqual(self.call("POST", path, {"depot_id": south}, token="manager")[0], 200)
        full = self.call("POST", f"/transfers/assets/{other}", {"depot_id": south}, token="manager")
        self.assertEqual(full[0], 409)
        _, listed = self.call("GET", "/transfers", token="manager")
        self.assertEqual([(row["origin"], row["target"]) for row in listed["items"]], [("North", "South")])


class Webhooks(DepotCase):
    def register(self, **body):
        body = {"url": "https://hooks.example.test/depot", "events": ["reservation.held"], **body}
        return self.call("POST", "/webhooks", body, token="manager")

    def deliveries(self):
        return self.db.execute("SELECT * FROM webhook_deliveries ORDER BY id").fetchall()

    def test_register_and_remove(self):
        status, endpoint = self.register()
        self.assertEqual((status, len(endpoint["signing_secret"])), (200, 64))
        self.assertEqual(self.register(url="http://hooks.example.test")[0], 400)
        self.assertEqual(self.register(events=["reservation.lost"])[0], 400)
        _, listed = self.call("GET", "/webhooks", token="manager")
        self.assertNotIn("signing_secret", listed["items"][0])
        self.assertEqual(self.call("POST", f"/webhooks/{endpoint['id']}/remove", token="manager")[0], 200)

    def test_delivers_once(self):
        self.register()
        self.book()
        with mock.patch("depot.outbound.post", return_value=204) as post:
            webhooks.deliver_due(self.app)
            webhooks.deliver_due(self.app)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(self.deliveries()[0]["status"], "delivered")

    def test_tries_again_later_and_gives_up(self):
        self.register()
        self.book()
        with mock.patch("depot.outbound.post", return_value=500) as post:
            for _ in range(webhooks.ATTEMPTS + 2):
                webhooks.deliver_due(self.app)
                self.db.execute("UPDATE webhook_deliveries SET next_at = ?", (clock.stamp(clock.now()),))
        self.assertEqual((post.call_count, self.deliveries()[0]["status"]), (webhooks.ATTEMPTS, "failed"))
