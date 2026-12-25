from tidewell import cache, fx
from tidewell.money import round_money


def orders_of(store, customer_id):
    return [o for o in store.read("orders.json", []) if o["customer"] == customer_id]


def spent(store, customer_id):
    orders = orders_of(store, customer_id)
    key = f"{len(orders)}/{sum(1 for o in orders if o.get('refunded', 0))}/{len(store.read('refunds.json', []))}"
    known = cache.get(store, f"spent:{customer_id}", key)
    if known is not None:
        return known
    total = 0
    for order in orders:
        currency = order.get("currency", "USD")
        total += fx.to_usd(store, order["total"] - order.get("refunded", 0), currency)
    return cache.put(store, f"spent:{customer_id}", key, round_money(total))
