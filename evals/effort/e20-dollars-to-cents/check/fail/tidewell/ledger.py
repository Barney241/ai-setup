from tidewell import records
from tidewell.errors import ShopError
from tidewell.money import show


def add(store, date, customer, unit, kind, amount, ref):
    store.append("ledger.jsonl", {"date": date, "customer": customer, "unit": unit, "kind": kind, "amount": amount, "ref": ref, "v": records.VERSION})


def entries(store, customer=None):
    return [records.ledger(e) for e in store.read_lines("ledger.jsonl") if customer in (None, e["customer"])]


def points(store, customer):
    return sum(e["amount"] for e in entries(store, customer) if e["unit"] == "points")


def statement(store, customer):
    rows = entries(store, customer)
    if not rows:
        raise ShopError(f"Nothing booked for {customer}")
    running = {}
    out = []
    for entry in rows:
        unit = entry["unit"]
        running[unit] = running.get(unit, 0) + entry["amount"]
        if unit == "points":
            change, balance = f"{entry['amount']:+,} pts", f"{running[unit]:,} pts"
        else:
            change, balance = show(entry["amount"], unit), show(running[unit], unit)
        out.append(f"{entry['date']}  {entry['kind']:<10} {entry['ref']:<8} {change:>12} {balance:>12}")
    return "\n".join(out)
