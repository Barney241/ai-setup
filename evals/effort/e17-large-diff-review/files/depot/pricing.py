from depot import assets, clock, customers, rates, tariffs
from depot.errors import HttpError

LONGEST_DAYS = 180


def period(body):
    start, end = clock.parse(body.get("starts_at")), clock.parse(body.get("ends_at"))
    if end <= start:
        raise HttpError(400, "the end must be after the start")
    if (end - start).days >= LONGEST_DAYS:
        raise HttpError(400, f"a reservation is at most {LONGEST_DAYS} days")
    return start, end


def quote(db, customer, asset_id, start, end):
    card = tariffs.card(db, asset_id)
    discount = customer["discount_percent"]
    if discount:
        for field in ("hour_cents", "day_cents"):
            card[field] = card[field] * (100 - discount) // 100
    units = rates.billable(start, end)
    return {
        "price_cents": rates.rent(card, units),
        "deposit_cents": card["deposit_cents"],
        "discount_percent": discount,
        "quarters": units,
    }


def preview(app, user, request):
    start, end = period(request.body)
    asset = assets.load_rentable(app.db, user["tenant_id"], request.body.get("asset_id"))
    customer = customers.load(app.db, user["tenant_id"], request.body.get("customer_id"))
    return quote(app.db, customer, asset["id"], start, end)
