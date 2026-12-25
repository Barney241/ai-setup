from tidewell import customers, orders
from tidewell.currency import NAMES, digits


def words(amount, currency):
    if not digits(currency):
        return f"{int(amount)} {NAMES[currency]}"
    return f"{int(amount)} {NAMES[currency]} and {round((amount - int(amount)) * 100):02d}/100"


def invoice(store, order_id):
    order = orders.get(store, order_id)
    currency = orders.currency_of(order)
    places = digits(currency)
    rows = [f"INVOICE {order_id}", f"{customers.name(store, order['customer'])}, {order['placed']}", ""]
    for entry in order["lines"]:
        rows.append(f"{entry['name'][:24]:<24} {entry['qty']:>6} {entry['amount']:>12.{places}f}")
    for label, field in (("Discount", "discount"), ("Shipping", "shipping"), ("Tax", "tax"), ("Donation", "donation")):
        value = order.get(field, 0)
        if value:
            rows.append(f"{label:<31} {-value if field == 'discount' else value:>12.{places}f}")
    rows.append(f"{'Total ' + currency:<31} {order['total']:>12.{places}f}")
    rows.append(f"In words: {words(order['total'], currency)}")
    return "\n".join(rows)
