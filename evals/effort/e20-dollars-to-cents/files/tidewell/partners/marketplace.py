from tidewell import catalog, customers, orders, pricing, shipping
from tidewell.money import parse, round_money

TOLERANCE = {"USD": 0.5, "EUR": 0.5, "JPY": 50}


def take(store, today, message):
    currency = message["currency"]
    customers.get(store, message["customer"])
    products = [(catalog.find(store, row["sku"]), row["qty"]) for row in message["lines"]]
    lines = []
    for (product, qty), row in zip(products, message["lines"]):
        unit = parse(row["price"], currency)
        entry = {"sku": product["sku"], "name": product["name"], "qty": qty, "unit": product["unit"], "unit_price": unit, "off": 0}
        lines.append({**entry, "amount": round_money(unit * qty, currency)})
    subtotal = pricing.subtotal(lines, currency)
    freight = parse(message.get("shipping", "0"), currency)
    ours = round_money(subtotal + freight, currency)
    theirs = parse(message["total"], currency)
    gap = round_money(theirs - ours, currency)
    if abs(gap) > TOLERANCE[currency]:
        return {"ref": message["ref"], "accepted": False, "expected": ours, "received": theirs, "difference": gap}
    order = orders.record(store, today, {
        "customer": message["customer"],
        "currency": currency,
        "lines": lines,
        "weight": shipping.weight(products),
        "coupon": None,
        "subtotal": subtotal,
        "discount": 0,
        "shipping": round_money(freight + gap, currency),
        "tax": 0,
        "donation": 0,
        "total": theirs,
    }, source="marketplace")
    return {"ref": message["ref"], "accepted": True, "order": order["id"], "total": theirs, "difference": gap}
