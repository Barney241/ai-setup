import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import shipping


class ShippingTests(unittest.TestCase):
    def test_small_orders_pay(self):
        self.assertEqual(shipping.cost(49.99), 4.90)

    def test_fifty_ships_free(self):
        self.assertEqual(shipping.cost(50.00), 0.0)

    def test_express_always_pays(self):
        self.assertEqual(shipping.cost(80.00, "express"), 9.90)


if __name__ == "__main__":
    unittest.main()
