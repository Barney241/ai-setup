from tidewell import ledger, orders
from tidewell.errors import ShopError
from tidewell.money import show


def charge(store, order_id):
    order = orders.get(store, order_id)
    currency = orders.currency_of(order)
    left = orders.open_amount(order)
    if left <= 0:
        raise ShopError(f"{order_id} is already paid")
    return {
        "reference": order_id,
        "currency": currency.lower(),
        "amount": left,
        "text": f"Tidewell {order_id} {show(left, currency)}",
    }


def receive(store, today, event):
    order = orders.get(store, event["reference"])
    currency = orders.currency_of(order)
    if event["currency"].upper() != currency:
        raise ShopError(f"{order['id']} is in {currency}")
    amount = event["amount"]
    order["paid"] = order.get("paid", 0) + amount
    left = orders.open_amount(order)
    order["status"] = "paid" if left <= 0 else "part paid"
    orders.save(store, order)
    ledger.add(store, today, order["customer"], currency, "payment", -amount, order["id"])
    if left < 0:
        return f"{order['id']} paid, {show(-left, currency)} too much"
    if left:
        return f"{order['id']} part paid, {show(left, currency)} open"
    return f"{order['id']} paid"
