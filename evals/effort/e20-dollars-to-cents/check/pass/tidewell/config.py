def load(store):
    return store.read("config.json", {})


def tax_rate(store, region):
    return load(store).get("tax", {}).get(region, 0)


def plan(store, name):
    return load(store).get("plans", {}).get(name)
