from tidewell import config
from tidewell.errors import ShopError
from tidewell.money import to_cents

FRAGILE = {"USD": 3, "EUR": 3, "JPY": 400}


def weight(products):
    return round(sum(product["weight"] * qty for product, qty in products), 3)


def free_from(settings, currency):
    return to_cents(settings["free_shipping_over"][currency], currency)


def cost(store, products, goods, currency, waived=False):
    settings = config.load(store)
    extra = 0
    if any(product.get("fragile") for product, _ in products):
        extra = to_cents(settings.get("fragile_fee", {}).get(currency, FRAGILE[currency]), currency)
    if waived or goods >= free_from(settings, currency):
        return extra
    heavy = weight(products)
    for limit, rate in settings["shipping"][currency]:
        if heavy <= limit:
            return to_cents(rate, currency) + extra
    raise ShopError(f"Too heavy to ship: {heavy} kg")


def missing_for_free(store, goods, currency):
    return max(free_from(config.load(store), currency) - goods, 0)
