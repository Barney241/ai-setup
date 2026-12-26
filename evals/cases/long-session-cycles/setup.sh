PYTHONDONTWRITEBYTECODE=1 python3 "$(dirname "$0")/make.py"
git add journals
git -c user.name=Eval -c user.email=eval@example.invalid commit -q -m "journals"
