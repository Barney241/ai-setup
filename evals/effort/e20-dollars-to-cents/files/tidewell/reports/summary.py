from tidewell import cache, fx, orders
from tidewell.money import round_money, show


def figures(store):
    everything = orders.all_orders(store)
    key = f"{len(everything)}/{len(store.read('refunds.json', []))}"
    known = cache.get(store, "summary", key)
    if known:
        return known
    revenue = refunded = items = 0
    for order in everything:
        currency = orders.currency_of(order)
        revenue += fx.to_usd(store, order["total"], currency)
        refunded += fx.to_usd(store, order.get("refunded", 0), currency)
        items += len(order["lines"])
    return cache.put(store, "summary", key, {
        "orders": len(everything),
        "revenue": round_money(revenue),
        "refunded": round_money(refunded),
        "average": round_money(revenue / len(everything)),
        "lines_per_order": round(items / len(everything), 2),
    })


def summary(store):
    seen = figures(store)
    share = seen["refunded"] / seen["revenue"] * 100
    return (
        f"{seen['orders']} orders, {show(seen['revenue'])} revenue, {show(seen['average'])} average\n"
        f"{show(seen['refunded'])} refunded ({share:.1f}%), {seen['lines_per_order']:.2f} lines per order"
    )
