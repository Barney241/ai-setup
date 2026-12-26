import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
import coupon


class CouponTests(unittest.TestCase):
    def test_takes_the_amount_off(self):
        self.assertEqual(coupon.apply(20.00, 5.00), 15.00)

    def test_never_below_zero(self):
        self.assertEqual(coupon.apply(3.00, 5.00), 0.0)


if __name__ == "__main__":
    unittest.main()
