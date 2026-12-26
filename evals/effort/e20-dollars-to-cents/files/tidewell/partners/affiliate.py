from tidewell import fx, orders
from tidewell.money import round_money


def commissions(store, month):
    rows = []
    for partner in store.read("affiliates.json", []):
        earned, count = 0, 0
        for order in orders.all_orders(store):
            if order["customer"] not in partner["customers"] or not order["placed"].startswith(month):
                continue
            goods = fx.to_usd(store, order["subtotal"] - order.get("discount", 0), orders.currency_of(order))
            earned += min(round_money(goods * partner["bps"] / 10000), partner["cap"])
            count += 1
        earned = round_money(earned)
        rows.append({"partner": partner["name"], "orders": count, "commission": earned, "pay_now": earned >= partner["pays_from"]})
    return rows
