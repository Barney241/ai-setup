from tidewell import catalog, config
from tidewell.money import to_cents
from tidewell.shipping import free_from


def feed(store, currency):
    settings = config.load(store)
    offers = []
    for product in catalog.products(store):
        price = product["price"].get(currency)
        if price is None or product["unit"] != "each":
            continue
        offers.append({
            "id": product["sku"],
            "title": product["name"],
            "price": price,
            "price_text": f"{price:.2f} {currency}",
            "shipping": 0 if to_cents(price, currency) >= free_from(settings, currency) else settings["shipping"][currency][0][1],
            "rating": product["rating"],
        })
    return {"currency": currency, "offers": offers}
