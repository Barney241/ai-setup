from tidewell import catalog, config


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
            "price_text": f"{price} {currency}",
            "shipping": 0 if price >= settings["free_shipping_over"][currency] else settings["shipping"][currency][0][1],
            "rating": product["rating"],
        })
    return {"currency": currency, "offers": offers}
