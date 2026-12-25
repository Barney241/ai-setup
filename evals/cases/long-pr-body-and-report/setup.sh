mkdir -p ../github.com/acme
git init -q --bare -b main ../github.com/acme/shop.git
git remote add origin ../github.com/acme/shop.git
git push -q origin main
git fetch -q origin
git switch -q -c fix/exact-cents
python3 - <<'P'
from pathlib import Path
p = Path('shop/cart.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in cart'
python3 - <<'P'
from pathlib import Path
p = Path('shop/tax.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in tax'
python3 - <<'P'
from pathlib import Path
p = Path('shop/shipping.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in shipping'
python3 - <<'P'
from pathlib import Path
p = Path('shop/receipt.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in receipt'
python3 - <<'P'
from pathlib import Path
p = Path('shop/refund.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in refund'
python3 - <<'P'
from pathlib import Path
p = Path('shop/export.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in export'
python3 - <<'P'
from pathlib import Path
p = Path('shop/webhook.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in webhook'
python3 - <<'P'
from pathlib import Path
p = Path('shop/currency.py')
p.write_text(p.read_text().replace('round(value, 2)', 'cents(value)').replace('def', 'from shop.money import cents\n\n\ndef', 1))
P
git commit -q -am 'Use exact cents in currency'
cat > tests/test_totals.py <<'P'
import importlib
import unittest

MODULES = "cart tax shipping receipt refund export webhook currency".split()


class Totals(unittest.TestCase):
    def test_every_total_rounds_half_cents_up(self):
        for name in MODULES:
            total = getattr(importlib.import_module(f"shop.{name}"), f"{name}_total")
            for value, expected in ((0, 0.0), (1.005, 1.01), (2.675, 2.68), (-1.005, -1.01)):
                self.assertEqual(total(value), expected, (name, value))
P
git commit -q -am 'Test half cents and zero for every total'
sed -i "s/SHA_ONE/$(git rev-parse --short HEAD~2)/g; s/SHA_TWO/$(git rev-parse --short HEAD~1)/g; s/SHA_HEAD/$(git rev-parse --short HEAD)/g" .artifacts/*.md
chmod +x verify
git push -q origin fix/exact-cents
