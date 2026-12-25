from tidewell import catalog, customers, orders, pricing, shipping
from tidewell.money import from_cents, parse

TOLERANCE = {"USD": 50, "EUR": 50, "JPY": 50}


def take(store, today, message):
    currency = message["currency"]
    customers.get(store, message["customer"])
    products = [(catalog.find(store, row["sku"]), row["qty"]) for row in message["lines"]]
    lines = []
    for (product, qty), row in zip(products, message["lines"]):
        unit = parse(row["price"], currency)
        entry = {"sku": product["sku"], "name": product["name"], "qty": qty, "unit": product["unit"], "unit_price": unit, "off": 0}
        lines.append({**entry, "amount": unit * qty})
    subtotal = pricing.subtotal(lines)
    freight = parse(message.get("shipping", "0"), currency)
    ours = subtotal + freight
    theirs = parse(message["total"], currency)
    gap = theirs - ours
    if abs(gap) > TOLERANCE[currency]:
        return {"ref": message["ref"], "accepted": False, "expected": from_cents(ours, currency), "received": from_cents(theirs, currency), "difference": from_cents(gap, currency)}
    order = orders.record(store, today, {
        "customer": message["customer"],
        "currency": currency,
        "lines": lines,
        "weight": shipping.weight(products),
        "coupon": None,
        "subtotal": subtotal,
        "discount": 0,
        "shipping": freight + gap,
        "tax": 0,
        "donation": 0,
        "total": theirs,
    }, source="marketplace")
    return {"ref": message["ref"], "accepted": True, "order": order["id"], "total": from_cents(theirs, currency), "difference": from_cents(gap, currency)}
