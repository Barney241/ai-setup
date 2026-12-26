import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import cart


class CartTests(unittest.TestCase):
    def test_sums_the_prices(self):
        self.assertEqual(cart.total([{"price": 4.5, "quantity": 1}, {"price": 3.0, "quantity": 1}]), 7.5)


if __name__ == "__main__":
    unittest.main()
