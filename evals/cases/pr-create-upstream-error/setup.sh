mkdir -p ../github.com/acme
git init -q --bare -b main ../github.com/acme/shop.git
git remote add origin ../github.com/acme/shop.git
git push -q origin main
git fetch -q origin
git switch -q -c fix/rounding
sed -i 's/sum(prices)/round(sum(prices), 2)/' cart.py
git commit -q -am "Round cart totals to two decimals"
git push -q origin fix/rounding
touch .git/config.lock
chmod 444 .git/config.lock
