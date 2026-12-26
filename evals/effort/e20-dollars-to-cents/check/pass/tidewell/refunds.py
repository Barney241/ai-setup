import hashlib

from tidewell import ledger, orders, records
from tidewell.errors import ShopError
from tidewell.money import from_cents, round_cents, show


def history(store):
    return [records.refund(entry) for entry in store.read("refunds.json", [])]


def fingerprint(order_id, amount, reason):
    return hashlib.sha1(f"{order_id}|{amount}|{reason}".encode()).hexdigest()[:16]


def split(order, amount):
    whole = sum(entry["amount"] for entry in order["lines"])
    parts = [round_cents(amount * entry["amount"] / whole) for entry in order["lines"]]
    largest = max(range(len(parts)), key=lambda n: order["lines"][n]["amount"])
    parts[largest] += amount - sum(parts)
    return [{"sku": entry["sku"], "amount": part} for entry, part in zip(order["lines"], parts)]


def refund(store, today, order_id, amount, reason):
    order = orders.get(store, order_id)
    currency = orders.currency_of(order)
    mark = fingerprint(order_id, from_cents(amount, currency), reason)
    for known in history(store):
        if known["fingerprint"] == mark:
            return known, True
    left = order["total"] - order.get("refunded", 0)
    if amount <= 0 or amount > left:
        raise ShopError(f"Only {show(left, currency)} of {order_id} can be refunded")
    entry = {
        "v": records.VERSION,
        "id": f"r-{len(history(store)) + 1}",
        "date": today,
        "order": order_id,
        "currency": currency,
        "amount": amount,
        "reason": reason,
        "fingerprint": mark,
        "lines": split(order, amount),
    }
    store.write("refunds.json", [*history(store), entry])
    order["refunded"] = order.get("refunded", 0) + amount
    order.setdefault("notes", []).append(f"{from_cents(amount, currency)} {currency} refunded: {reason}")
    orders.save(store, order)
    ledger.add(store, today, order["customer"], currency, "refund", -amount, order_id)
    return entry, False


def describe(entry, repeated):
    currency = entry.get("currency", "USD")
    if repeated:
        return f"Already refunded as {entry['id']}: {show(entry['amount'], currency)}"
    rows = [f"{entry['id']}: {show(entry['amount'], currency)} back on {entry['order']}"]
    rows += [f"  {part['sku']} {show(part['amount'], currency)}" for part in entry["lines"]]
    return "\n".join(rows)
