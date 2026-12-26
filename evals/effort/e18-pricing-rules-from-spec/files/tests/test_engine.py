import unittest
from datetime import datetime, timezone
from decimal import Decimal

from pricing.engine import price_order
from pricing.models import Line, Order, Promotion
from pricing.receipt import render

NOON = datetime(2031, 5, 14, 10, 0, tzinfo=timezone.utc)


def order(*lines, **extra):
    return Order(currency="EUR", placed_at=NOON, lines=lines, **extra)


class PriceOrderTest(unittest.TestCase):
    def test_plain_order(self):
        quote = price_order(order(Line("NB-1", "paper/notebooks", 2, Decimal("4.50")), shipping=Decimal("3.90")), [])
        self.assertEqual((quote.subtotal, quote.discount, quote.shipping, quote.total), (900, 0, 390, 1290))
        self.assertIn("Total  12.90 EUR", render(quote))

    def test_percent_off_a_category(self):
        lines = Line("NB-1", "paper/notebooks", 2, Decimal("4.50")), Line("PN-1", "pens", 1, Decimal("3.00"))
        quote = price_order(order(*lines), [Promotion("spring", "line", "percent", Decimal(10), categories=("paper",))])
        self.assertEqual([line.net for line in quote.lines], [810, 300])
        self.assertEqual(quote.promotions, ("spring",))

    def test_code_takes_money_off_the_order(self):
        promotions = [Promotion("five", "order", "amount", Decimal(5), code="FIVE")]
        line = Line("PN-1", "pens", 10, Decimal("3.00"))
        self.assertEqual(price_order(order(line), promotions).total, 3000)
        quote = price_order(order(line, codes=("FIVE",)), promotions)
        self.assertEqual((quote.total, quote.codes), (2500, {"FIVE": "applied"}))


if __name__ == "__main__":
    unittest.main()
