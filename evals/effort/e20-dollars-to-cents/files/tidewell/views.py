from tidewell import orders

MONEY = ("subtotal", "discount", "shipping", "tax", "donation", "total", "gift_paid", "paid", "refunded")


def order_view(store, order_id):
    order = orders.get(store, order_id)
    view = {
        "id": order["id"],
        "placed": order["placed"],
        "currency": orders.currency_of(order),
        "status": order["status"],
        "weight": order.get("weight"),
        "lines": [
            {"sku": e["sku"], "qty": e["qty"], "unit_price": e["unit_price"], "amount": e["amount"]} for e in order["lines"]
        ],
        "open": orders.open_amount(order),
        "notes": order.get("notes", []),
    }
    for field in MONEY:
        view[field] = order.get(field, 0)
    return view
