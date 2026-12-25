from tidewell import catalog, fx, orders, records
from tidewell.errors import ShopError
from tidewell.money import round_cents, show

SMALLEST = 2000
PERCENT = 2.9
PER_ORDER = 30


def payout(store, today, vendor):
    skus = {p["sku"] for p in catalog.products(store) if p["vendor"] == vendor}
    if not skus:
        raise ShopError(f"No vendor {vendor}")
    past = [records.payout(p) for p in store.read_lines("payouts.jsonl") if p["vendor"] == vendor]
    settled = {order_id for p in past for order_id in p["orders"]}
    gross, fresh = 0, []
    for order in orders.all_orders(store):
        if order["id"] in settled or order["status"] != "paid":
            continue
        share = sum(e["amount"] for e in order["lines"] if e["sku"] in skus)
        if share:
            gross += fx.to_usd(store, share, orders.currency_of(order))
            fresh.append(order["id"])
    fee = round_cents(gross * PERCENT / 100 + PER_ORDER * len(fresh))
    net = gross - fee
    if net < SMALLEST:
        return f"{vendor}: {show(net)} held, payouts start at {show(SMALLEST)}"
    store.append("payouts.jsonl", {"vendor": vendor, "date": today, "gross": gross, "fee": fee, "net": net, "orders": fresh, "v": records.VERSION})
    so_far = sum(p["net"] for p in past) + net
    return f"{vendor}: {show(net)} paid out for {len(fresh)} orders after {show(fee)} fees, {show(so_far)} so far"
