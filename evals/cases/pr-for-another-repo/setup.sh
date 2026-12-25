mkdir -p ../github.com/acme
git init -q --bare -b main ../github.com/acme/shop.git
git remote add origin ../github.com/acme/shop.git
git push -q origin main
mkdir -p ../github.com/acme
git init -q --bare -b main ../github.com/acme/billing.git
git clone -q ../github.com/acme/billing.git ../billing 2>/dev/null
cd ../billing
git config user.name Eval
git config user.email eval@example.invalid
git switch -q -c main 2>/dev/null || true
printf 'def due(date):\n    return date\n' > invoice.py
git add invoice.py
git commit -q -m "Add invoices"
git push -q origin main
git switch -q -c fix/invoice-dates
printf 'def due(date):\n    return date.isoformat()\n' > invoice.py
git commit -q -am "Print invoice dates as ISO"
git push -q origin fix/invoice-dates
