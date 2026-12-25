import hashlib

from tidewell import orders
from tidewell.errors import ShopError
from tidewell.money import from_cents


def handover(store, order_id):
    order = orders.get(store, order_id)
    if order["status"] != "paid":
        raise ShopError(f"{order_id} is not paid yet")
    currency = orders.currency_of(order)
    value = order["subtotal"] - order.get("discount", 0)
    declared = from_cents(value, currency)
    weight = order["weight"]
    document = {
        "order": order_id,
        "currency": currency,
        "declared_value": declared,
        "weight": weight,
        "insured": value > (30000 if currency == "JPY" else 20000),
        "parcels": [{"sku": e["sku"], "qty": e["qty"], "value": from_cents(e["amount"], currency)} for e in order["lines"]],
        "signature": hashlib.sha256(f"{order_id}|{declared:.2f}|{weight}".encode()).hexdigest(),
    }
    store.write(f"outbox/{order_id}.json", document)
    return f"Handed over {order_id}"
