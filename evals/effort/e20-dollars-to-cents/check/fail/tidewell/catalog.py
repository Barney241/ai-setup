from tidewell.errors import ShopError
from tidewell.money import from_cents, rate_in_cents


def products(store):
    return store.read("catalog.json", [])


def find(store, sku):
    for product in products(store):
        if product["sku"] == sku:
            return product
    raise ShopError(f"No product {sku}")


def price(product, currency):
    if currency not in product["price"]:
        raise ShopError(f"{product['name']} is not sold in {currency}")
    return rate_in_cents(product["price"][currency], currency)


def set_price(store, sku, currency, value):
    items = products(store)
    for product in items:
        if product["sku"] == sku:
            product["price"][currency] = from_cents(value, currency)
    store.write("catalog.json", items)
