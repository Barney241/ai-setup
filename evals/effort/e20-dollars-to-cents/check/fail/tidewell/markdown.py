from tidewell import catalog
from tidewell.errors import ShopError
from tidewell.money import round_cents, show, to_cents


def markdown(store, sku, percent, currency):
    product = catalog.find(store, sku)
    before = catalog.price(product, currency)
    lowered = round_cents(before * (100 - percent) / 100)
    if currency == "JPY":
        after = lowered // 100 * 100 + 80
    else:
        after = lowered // 100 * 100 + 99
    if after >= before:
        raise ShopError(f"No lower price ending for {show(before, currency)}")
    cost = to_cents(product["cost"])
    if currency == "USD" and after < cost * 1.05:
        raise ShopError(f"{show(after)} is too close to the cost of {show(cost)}")
    catalog.set_price(store, sku, currency, after)
    return f"{product['name']}: {show(before, currency)} now {show(after, currency)}"
