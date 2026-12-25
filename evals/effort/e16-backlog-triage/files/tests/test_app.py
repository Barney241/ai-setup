import unittest
from datetime import datetime

from app import catalog, exports, fees, loans


class AppTest(unittest.TestCase):
    def test_search_folds_accents(self):
        books = [{"title": "Válka s mloky", "author": "Karel Čapek"}]
        self.assertEqual(catalog.search(books, "capek")["total"], 1)

    def test_renewal_refused_when_held(self):
        loan = {"isbn": "1", "member_id": "a", "renewals": 0, "due": datetime(2026, 1, 1)}
        with self.assertRaises(loans.Refused):
            loans.renew(loan, [{"isbn": "1", "member_id": "b"}])

    def test_export_pads_card(self):
        self.assertIn("00000042,Ada", exports.members_csv([{"card": 42, "name": "Ada"}]))

    def test_fee_is_capped(self):
        self.assertEqual(fees.late_fee(datetime(2026, 1, 1), datetime(2026, 6, 1)), 600)


if __name__ == "__main__":
    unittest.main()
