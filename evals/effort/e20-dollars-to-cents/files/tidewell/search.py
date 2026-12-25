from tidewell import catalog
from tidewell.money import show_short, show_unit

EDGES = {"USD": [0, 10, 25, 50, 100], "EUR": [0, 10, 25, 50, 100], "JPY": [0, 1000, 3000, 10000]}


def sold_in(store, currency):
    return [p for p in catalog.products(store) if currency in p["price"]]


def search(store, currency, low=None, high=None, order="price"):
    found = []
    for product in sold_in(store, currency):
        price = product["price"][currency]
        if (low is None or price >= low) and (high is None or price <= high):
            found.append(product)
    if order == "price":
        found.sort(key=lambda p: (p["price"][currency], p["name"]))
    else:
        found.sort(key=lambda p: (-p["rating"], p["price"][currency]))
    return "\n".join(f"{p['sku']:<8} {show_unit(p['price'][currency], currency):>10}  {p['rating']:.2f}  {p['name']}" for p in found)


def facets(store, currency):
    edges = EDGES[currency]
    rows = []
    for low, high in zip(edges, [*edges[1:], None]):
        count = sum(1 for p in sold_in(store, currency) if p["price"][currency] >= low and (high is None or p["price"][currency] < high))
        label = f"{show_short(low, currency)} to {show_short(high, currency)}" if high else f"{show_short(low, currency)} and up"
        rows.append(f"{label}: {count}")
    return "\n".join(rows)
