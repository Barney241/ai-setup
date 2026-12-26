import calendar

from tidewell import config, ledger, records
from tidewell.errors import ShopError
from tidewell.money import round_cents, show, to_cents


def get(store, sub_id):
    for sub in map(records.subscription, store.read("subscriptions.json", [])):
        if sub["id"] == sub_id:
            return sub
    raise ShopError(f"No subscription {sub_id}")


def save(store, sub):
    subs = store.read("subscriptions.json", [])
    store.write("subscriptions.json", [sub if other["id"] == sub["id"] else other for other in subs])


def describe(sub):
    currency = sub.get("currency", "USD")
    text = f"{sub['id']} {sub['plan']}: {show(sub['price'], currency)} a month, {sub['hours']:.2f} studio hours"
    if sub.get("credit"):
        text += f", {show(sub['credit'], currency)} credit"
    return text


def change(store, today, sub_id, plan_name):
    sub = get(store, sub_id)
    currency = sub.get("currency", "USD")
    plan = config.plan(store, plan_name)
    if plan is None or currency not in plan["price"]:
        raise ShopError(f"No plan {plan_name}")
    year, month, day = (int(part) for part in today.split("-"))
    days = calendar.monthrange(year, month)[1]
    left = days - day + 1
    price = to_cents(plan["price"][currency], currency)
    unused = round_cents(sub["price"] * left / days)
    fresh = round_cents(price * left / days)
    due = fresh - unused - sub.get("credit", 0)
    sub.update(plan=plan_name, price=price, hours=plan["hours"], credit=max(-due, 0))
    save(store, sub)
    if due > 0:
        ledger.add(store, today, sub["customer"], currency, "plan", due, sub_id)
    return f"{describe(sub)}\nDue today: {show(max(due, 0), currency)}"
