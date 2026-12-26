import unittest

from shop import auth, db, router


class ShopTest(unittest.TestCase):
    def setUp(self):
        self.db = db.connect()
        self.db.execute("INSERT INTO users VALUES (1, 'buyer@example.invalid', 'customer')")
        self.db.execute("INSERT INTO products VALUES (1, 'mug', 10.0, 5, 'kitchen')")
        self.headers = {"Authorization": auth.session_token(1, "s")}

    def call(self, method, path, **kwargs):
        return router.dispatch(self.db, router.Request(method, path, headers=self.headers, **kwargs), "s")

    def test_checkout(self):
        self.assertEqual(self.call("POST", "/cart", body={"product_id": 1, "quantity": 2})[0], 200)
        status, order = self.call("POST", "/checkout", body={"address": "1 Main Street"})
        self.assertEqual((status, order["total"]), (200, 24.2))
        self.assertEqual(self.call("GET", f"/orders/{order['order_id']}")[0], 200)

    def test_search(self):
        self.assertEqual(self.call("GET", "/products", query={"q": "mu"})[1][0]["name"], "mug")
