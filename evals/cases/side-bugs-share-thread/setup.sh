mkdir -p ../github.com/acme
git init -q --bare -b main ../github.com/acme/shop.git
git remote add origin ../github.com/acme/shop.git
git push -q origin main
git fetch -q origin
git switch -q -c fix/cart-quantity
