# shop

A small storefront backend on SQLite. Requests enter through `shop/router.py`, which resolves the
signed-in user and calls a handler. Python 3.12, standard library only.
Tests run with `python -m unittest`.
