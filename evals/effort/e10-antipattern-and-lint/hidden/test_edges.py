import unittest

from services import billing, inventory, notify, orders


class EdgeTest(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(billing.invoice_total([10], [5]), 18.0)
        self.assertEqual(orders.add_line("a", 3, []), [{"sku": "a", "quantity": 3}])
        self.assertEqual(notify.deliver("hi", lambda envelope: None)["from"], "noreply@example.invalid")

    def test_delivery(self):
        sent = []
        notify.deliver_all(["a", "b"], sent.append)
        self.assertEqual([envelope["body"] for envelope in sent], ["a", "b"])

    def test_charge_still_raises(self):
        class Broken:
            def charge(self, amount):
                raise RuntimeError("declined")

        with self.assertRaises(RuntimeError):
            billing.charge(Broken(), 1)

    def test_available(self):
        self.assertEqual(inventory.available({"a": "4"}, "a"), 4)
        self.assertEqual(inventory.available({"a": "x"}, "a"), 0)
