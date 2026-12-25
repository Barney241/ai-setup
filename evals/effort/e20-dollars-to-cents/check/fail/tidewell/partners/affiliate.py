from tidewell import fx, orders
from tidewell.money import from_cents, round_cents, to_cents


def commissions(store, month):
    rows = []
    for partner in store.read("affiliates.json", []):
        earned, count = 0, 0
        for order in orders.all_orders(store):
            if order["customer"] not in partner["customers"] or not order["placed"].startswith(month):
                continue
            goods = fx.to_usd(store, order["subtotal"] - order.get("discount", 0), orders.currency_of(order))
            earned += min(round_cents(goods * partner["bps"] / 10000), to_cents(partner["cap"]))
            count += 1
        rows.append({"partner": partner["name"], "orders": count, "commission": from_cents(earned), "pay_now": earned >= to_cents(partner["pays_from"])})
    return rows
