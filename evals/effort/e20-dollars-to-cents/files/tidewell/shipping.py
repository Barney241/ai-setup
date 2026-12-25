from tidewell import config
from tidewell.errors import ShopError

FRAGILE = {"USD": 3, "EUR": 3, "JPY": 400}


def weight(products):
    return round(sum(product["weight"] * qty for product, qty in products), 3)


def cost(store, products, goods, currency, waived=False):
    settings = config.load(store)
    extra = 0
    if any(product.get("fragile") for product, _ in products):
        extra = settings.get("fragile_fee", {}).get(currency, FRAGILE[currency])
    if waived or goods >= settings["free_shipping_over"][currency]:
        return extra
    heavy = weight(products)
    for limit, rate in settings["shipping"][currency]:
        if heavy <= limit:
            return rate + extra
    raise ShopError(f"Too heavy to ship: {heavy} kg")


def missing_for_free(store, goods, currency):
    return max(config.load(store)["free_shipping_over"][currency] - goods, 0)
