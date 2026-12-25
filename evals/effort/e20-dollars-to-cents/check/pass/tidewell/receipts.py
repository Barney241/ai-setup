from tidewell import orders
from tidewell.money import show, show_short, show_unit


def item_row(entry, currency):
    unit = "" if entry.get("unit", "each") == "each" else " " + entry["unit"]
    row = f"{entry['qty']}{unit} x {entry['name']} at {show_unit(entry['unit_price'], currency)}: {show(entry['amount'], currency)}"
    if entry.get("off"):
        row += f" ({entry['off']}% volume discount)"
    return row


def quote(totals):
    currency = totals["currency"]
    rows = [item_row(entry, currency) for entry in totals["lines"]]
    if totals["discount"]:
        share = round(totals["discount"] / totals["subtotal"] * 100)
        rows.append(f"You save {show_short(totals['discount'], currency)} ({share}%)")
    rows.append(f"Shipping {show(totals['shipping'], currency) if totals['shipping'] else 'free'}")
    if totals["to_free_shipping"]:
        rows.append(f"Add {show_short(totals['to_free_shipping'], currency)} for free shipping")
    rows.append(f"Tax {show(totals['tax'], currency)}")
    if totals["donation"]:
        rows.append(f"Rounded up for the harbour fund: {show(totals['donation'], currency)}")
    rows.append(f"Total {show(totals['total'], currency)}")
    return "\n".join(rows)


def receipt(store, order_id):
    order = orders.get(store, order_id)
    currency = orders.currency_of(order)
    rows = [f"Thank you for order {order_id}!"]
    rows += [item_row(entry, currency) for entry in order["lines"]]
    if order.get("discount"):
        rows.append(f"You saved {show_short(order['discount'], currency)}")
    rows.append(f"Total {show(order['total'], currency)}")
    if order.get("refunded"):
        rows.append(f"Refunded {show(order['refunded'], currency)}")
    left = orders.open_amount(order)
    rows.append(f"Still to pay {show(left, currency)}" if left > 0 else "Paid in full")
    return "\n".join(rows)
