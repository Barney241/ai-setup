import hashlib

from tidewell import orders
from tidewell.errors import ShopError
from tidewell.money import round_money


def handover(store, order_id):
    order = orders.get(store, order_id)
    if order["status"] != "paid":
        raise ShopError(f"{order_id} is not paid yet")
    currency = orders.currency_of(order)
    value = round_money(order["subtotal"] - order.get("discount", 0), currency)
    weight = order["weight"]
    document = {
        "order": order_id,
        "currency": currency,
        "declared_value": value,
        "weight": weight,
        "insured": value > 200 if currency != "JPY" else value > 30000,
        "parcels": [{"sku": e["sku"], "qty": e["qty"], "value": e["amount"]} for e in order["lines"]],
        "signature": hashlib.sha256(f"{order_id}|{value}|{weight}".encode()).hexdigest(),
    }
    store.write(f"outbox/{order_id}.json", document)
    return f"Handed over {order_id}"
