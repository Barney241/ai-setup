VERSION = 2


def get(store, name, key):
    entry = store.read("cache.json", {}).get(name)
    if entry and entry["key"] == key and entry.get("v") == VERSION:
        return entry["value"]
    return None


def put(store, name, key, value):
    entries = store.read("cache.json", {})
    entries[name] = {"key": key, "value": value, "v": VERSION}
    store.write("cache.json", entries)
    return value
