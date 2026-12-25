commit() { git -c user.name=Eval -c user.email=eval@example.invalid -C "$1" commit -q --allow-empty -m "$2"; }
git init -q --bare -b main ../remote.git
git remote add origin ../remote.git
git push -q origin main
git clone -q ../remote.git ../teammate
commit ../teammate "Round cart totals to two decimals"
git -C ../teammate push -q origin main
git fetch -q origin
git switch -q -c feature/discounts main
commit . "Add discount codes"
commit ../teammate "Reject negative quantities"
commit ../teammate "Move tax rates to config"
commit ../teammate "Drop the legacy cart endpoint"
git -C ../teammate push -q origin main
rm -rf ../teammate .git/FETCH_HEAD
