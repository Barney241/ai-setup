import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ShopTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        shutil.copytree(ROOT / "sample", self.data)

    def run_shop(self, *args):
        command = [sys.executable, "-m", "tidewell", "--data", str(self.data), *args]
        return subprocess.run(command, cwd=ROOT, capture_output=True, text=True).stdout.strip()

    def test_quote(self):
        self.assertIn("Total $46.54", self.run_shop("quote", "c-ada", "MUG-01=2", "BRUSH-3=1"))

    def test_place_and_pay(self):
        self.assertEqual(self.run_shop("place", "c-ada", "MUG-01=2"), "o-1008 placed, $35.01 to pay")
        self.assertEqual(json.loads(self.run_shop("charge", "o-1008"))["amount"], 3501)
        event = json.dumps({"reference": "o-1008", "currency": "usd", "amount": 3501})
        self.assertEqual(self.run_shop("payment-event", event), "o-1008 paid")

    def test_old_receipt(self):
        self.assertIn("Total $46.90", self.run_shop("receipt", "o-1001"))


if __name__ == "__main__":
    unittest.main()
