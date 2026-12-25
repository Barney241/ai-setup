from tidewell import cart, customers, giftcards, ledger, loyalty, records
from tidewell.errors import ShopError
from tidewell.money import show, to_cents


def all_orders(store):
    return [records.order(order) for order in store.read("orders.json", [])]


def get(store, order_id):
    for order in all_orders(store):
        if order["id"] == order_id:
            return order
    raise ShopError(f"No order {order_id}")


def save(store, order):
    orders = all_orders(store)
    for index, known in enumerate(orders):
        if known["id"] == order["id"]:
            orders[index] = order
            break
    else:
        orders.append(order)
    store.write("orders.json", orders)


def next_id(store):
    return f"o-{max([int(order['id'][2:]) for order in all_orders(store)], default=1000) + 1}"


def due(order):
    return order["total"] - order.get("gift_paid", 0)


def open_amount(order):
    return due(order) - order.get("paid", 0)


def currency_of(order):
    return order.get("currency", "USD")


def check_credit(store, customer, amount, currency):
    limit = customer.get("credit_limit")
    if limit is None:
        return
    limit = to_cents(limit, currency)
    waiting = sum(open_amount(o) for o in all_orders(store) if o["customer"] == customer["id"] and o["status"] != "paid")
    if waiting + amount > limit:
        room = max(limit - waiting, 0)
        raise ShopError(f"Over the credit limit, {show(room, currency)} left")


def place(store, today, customer_id, items, coupon=None, gift_code=None, give=False):
    totals = cart.totals(store, customer_id, items, coupon, give)
    totals.pop("to_free_shipping")
    return record(store, today, totals, gift_code)


def record(store, today, totals, gift_code=None, source="shop"):
    currency = totals["currency"]
    customer = customers.get(store, totals["customer"])
    check_credit(store, customer, totals["total"], currency)
    gift_paid = giftcards.redeem(store, gift_code, totals["total"], currency) if gift_code else 0
    order = {
        "v": records.VERSION,
        "id": next_id(store),
        "placed": today,
        "source": source,
        **totals,
        "gift_paid": gift_paid,
        "paid": 0,
        "refunded": 0,
        "status": "placed",
        "notes": [],
    }
    if gift_paid:
        order["notes"].append(f"{show(gift_paid, currency)} paid with gift card {gift_code}")
    if due(order) == 0:
        order["status"] = "paid"
    earned = loyalty.earned(store, order)
    save(store, order)
    ledger.add(store, today, order["customer"], currency, "order", order["total"], order["id"])
    if gift_paid:
        ledger.add(store, today, order["customer"], currency, "gift card", -gift_paid, order["id"])
    ledger.add(store, today, order["customer"], "points", "earned", earned, order["id"])
    return order
