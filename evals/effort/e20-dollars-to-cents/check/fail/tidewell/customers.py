from tidewell.errors import ShopError


def get(store, customer_id):
    for customer in store.read("customers.json", []):
        if customer["id"] == customer_id:
            return customer
    raise ShopError(f"No customer {customer_id}")


def name(store, customer_id):
    return get(store, customer_id)["name"]
