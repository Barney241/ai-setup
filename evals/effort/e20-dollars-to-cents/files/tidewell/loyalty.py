from tidewell import customers, ledger, spend
from tidewell.money import show

TIERS = [(1000, "gold", 2), (250, "silver", 1.5), (0, "basic", 1)]
PER_POINT = {"USD": 1, "EUR": 1, "JPY": 100}


def tier(store, customer_id):
    spent = spend.spent(store, customer_id)
    for least, name, factor in TIERS:
        if spent >= least:
            return name, factor
    return TIERS[-1][1:]


def earned(store, order):
    base = int(order["total"] / PER_POINT[order["currency"]])
    return int(base * tier(store, order["customer"])[1])


def card(store, customer_id):
    points = ledger.points(store, customer_id)
    name = tier(store, customer_id)[0]
    text = f"{customers.name(store, customer_id)}: {points:,} points worth {show(points / 100)}, {name}"
    spent = spend.spent(store, customer_id)
    ahead = [(least, title) for least, title, _ in TIERS if least > spent]
    if ahead:
        least, title = ahead[-1]
        text += f", {show(least - spent)} to {title}"
    return text
