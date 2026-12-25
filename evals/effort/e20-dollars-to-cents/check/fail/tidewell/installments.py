from tidewell import orders
from tidewell.errors import ShopError
from tidewell.money import show

SMALLEST = {"USD": 1000, "EUR": 1000, "JPY": 1000}


def plan(store, order_id, count):
    order = orders.get(store, order_id)
    currency = orders.currency_of(order)
    left = orders.open_amount(order)
    if count < 2 or left / count < SMALLEST[currency]:
        raise ShopError(f"Each part must be at least {show(SMALLEST[currency], currency)}")
    part = left // count
    return [left - part * (count - 1)] + [part] * (count - 1)


def describe(store, order_id, count):
    currency = orders.currency_of(orders.get(store, order_id))
    return "\n".join(f"{n}. {show(part, currency)}" for n, part in enumerate(plan(store, order_id, count), 1))
