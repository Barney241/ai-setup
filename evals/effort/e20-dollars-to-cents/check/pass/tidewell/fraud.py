from tidewell import config, fx, orders, spend
from tidewell.money import to_cents


def risk(store, order_id):
    order = orders.get(store, order_id)
    total = fx.to_usd(store, order["total"], orders.currency_of(order))
    points = min(total / 1000, 40)
    reasons = []
    if total > to_cents(config.load(store).get("review_over", 400)):
        points += 30
        reasons.append("large order")
    earlier = len(spend.orders_of(store, order["customer"])) - 1
    if earlier:
        usual = (spend.spent(store, order["customer"]) - total) / earlier
        if total > usual * 3:
            points += 20
            reasons.append("far above usual")
    if order.get("gift_paid", 0) >= order["total"] * 0.5:
        points += 10
        reasons.append("mostly gift card")
    verdict = "review" if points >= 50 else "ok"
    return f"{order_id} risk {points:.1f} {verdict}" + (f": {', '.join(reasons)}" if reasons else "")
