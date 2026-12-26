import math

from tidewell import orders
from tidewell.currency import digits
from tidewell.errors import ShopError
from tidewell.money import round_money, show

SMALLEST = {"USD": 10, "EUR": 10, "JPY": 1000}


def plan(store, order_id, count):
    order = orders.get(store, order_id)
    currency = orders.currency_of(order)
    left = orders.open_amount(order)
    if count < 2 or left / count < SMALLEST[currency]:
        raise ShopError(f"Each part must be at least {show(SMALLEST[currency], currency)}")
    scale = 10 ** digits(currency)
    part = math.floor(round(left * scale) / count) / scale
    first = round_money(left - part * (count - 1), currency)
    return [first] + [part] * (count - 1)


def describe(store, order_id, count):
    currency = orders.currency_of(orders.get(store, order_id))
    return "\n".join(f"{n}. {show(part, currency)}" for n, part in enumerate(plan(store, order_id, count), 1))
