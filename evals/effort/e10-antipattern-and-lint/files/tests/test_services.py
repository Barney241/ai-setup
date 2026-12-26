import tempfile
import unittest
from pathlib import Path

from services import billing, inventory, notify, orders, reports


class Gateway:
    def charge(self, amount):
        return {"charged": amount}


class ServicesTest(unittest.TestCase):
    def test_load_orders(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "orders.json"
            path.write_text('[{"id": 1}]')
            self.assertEqual(orders.load_orders(path), [{"id": 1}])
            path.write_text("not json")
            self.assertEqual(orders.load_orders(path), [])
            self.assertEqual(orders.load_orders(Path(folder) / "missing.json"), [])

    def test_add_line(self):
        self.assertEqual(orders.add_line("a", 2, []), [{"sku": "a", "quantity": 2}])

    def test_failed_delivery_does_not_raise(self):
        def broken(envelope):
            raise ConnectionError("down")

        self.assertEqual(notify.deliver("hi", broken)["body"], "hi")

    def test_restock(self):
        self.assertEqual(inventory.restock({"a": 1}, "a", 2), {"a": 3})
        self.assertEqual(inventory.restock({}, "b", 2), {"b": 2})
        self.assertEqual(inventory.available({}, "a"), 0)

    def test_invoice(self):
        self.assertEqual(billing.invoice_total([10, 5]), 18.0)
        self.assertEqual(billing.charge(Gateway(), 3), {"charged": 3})

    def test_audit_failure_keeps_invoice(self):
        class Audit:
            def write(self, invoice):
                raise OSError("disk full")

        self.assertEqual(billing.record({"id": 7}, Audit()), {"id": 7})

    def test_reports(self):
        self.assertEqual(reports.render([{"sku": "a", "quantity": 1}]), "sku,quantity\na,1")
        self.assertEqual(reports.summary([1, 2]), "2 rows")
