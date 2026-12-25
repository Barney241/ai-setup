from tidewell import orders
from tidewell.money import from_cents

MONEY = ("subtotal", "discount", "shipping", "tax", "donation", "total", "gift_paid", "paid", "refunded")


def order_view(store, order_id):
    order = orders.get(store, order_id)
    currency = orders.currency_of(order)
    view = {
        "id": order["id"],
        "placed": order["placed"],
        "currency": currency,
        "status": order["status"],
        "weight": order.get("weight"),
        "lines": [
            {"sku": e["sku"], "qty": e["qty"], "unit_price": from_cents(e["unit_price"], currency), "amount": from_cents(e["amount"], currency)}
            for e in order["lines"]
        ],
        "open": from_cents(orders.open_amount(order), currency),
        "notes": order.get("notes", []),
    }
    for field in MONEY:
        view[field] = from_cents(order.get(field, 0), currency)
    return view
