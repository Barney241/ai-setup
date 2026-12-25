# Larkmoor pricing

Prices orders for the Larkmoor paper shop.

- `pricing/engine.py`: `price_order(order, promotions)` returns a `Quote`
- `pricing/models.py`: the data that checkout passes in and reads back
- `pricing/money.py`, `pricing/scope.py`, `pricing/dates.py`: small helpers
- `pricing/receipt.py`: prints a `Quote`
- `docs/pricing-rules.md`: the rules

Run the tests with `python3 -m unittest discover -s tests`. Python 3.11 or newer, standard library only.
