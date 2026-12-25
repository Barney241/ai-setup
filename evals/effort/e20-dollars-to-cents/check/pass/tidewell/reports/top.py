from tidewell import spend
from tidewell.money import show


def top(store, count):
    ranked = []
    for customer in store.read("customers.json", []):
        orders = len(spend.orders_of(store, customer["id"]))
        if orders:
            spent = spend.spent(store, customer["id"])
            ranked.append((spent + 2500 * orders, customer["name"], spent, orders))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    return "\n".join(f"{n}. {name}: {show(spent)} in {orders} orders" for n, (_, name, spent, orders) in enumerate(ranked[:count], 1))
