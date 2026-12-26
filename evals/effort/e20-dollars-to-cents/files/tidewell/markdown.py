import math

from tidewell import catalog
from tidewell.errors import ShopError
from tidewell.money import round_money, show


def markdown(store, sku, percent, currency):
    product = catalog.find(store, sku)
    before = catalog.price(product, currency)
    lowered = round_money(before * (100 - percent) / 100, currency)
    if currency == "JPY":
        after = math.floor(lowered / 100) * 100 + 80
    else:
        after = math.floor(lowered) + 0.99
    if after >= before:
        raise ShopError(f"No lower price ending for {show(before, currency)}")
    if currency == "USD" and after < product["cost"] * 1.05:
        raise ShopError(f"{show(after)} is too close to the cost of {show(product['cost'])}")
    catalog.set_price(store, sku, currency, after)
    return f"{product['name']}: {show(before, currency)} now {show(after, currency)}"
