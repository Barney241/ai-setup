from datetime import timedelta
from zoneinfo import ZoneInfo

from depot import (
    assets,
    audit,
    availability,
    clock,
    customers,
    deposits,
    invoices,
    locks,
    paging,
    pricing,
    tenants,
    webhooks,
)
from depot.db import transaction
from depot.errors import HttpError
from depot.gateway import Declined, GatewayTimeout

HOLD_MINUTES = 30
STATUSES = {"held", "confirmed", "out", "returned", "cancelled", "no_show"}
NOTE_LENGTH = 500


def load(db, tenant_id, reservation_id):
    row = db.execute(
        "SELECT * FROM reservations WHERE id = ? AND tenant_id = ?", (reservation_id, tenant_id)
    ).fetchone()
    if row is None:
        raise HttpError(404, "no such reservation")
    return row


def _note(body):
    note = str(body.get("note") or "").strip()
    if len(note) > NOTE_LENGTH:
        raise HttpError(400, "the note is too long")
    return note


def _insert(app, user, asset_id, customer, start, end, price, note):
    held_until = clock.stamp(clock.now() + timedelta(minutes=HOLD_MINUTES))
    row = app.db.execute(
        "INSERT INTO reservations"
        " (tenant_id, asset_id, customer_id, starts_at, ends_at, price_cents, status, held_until, note)"
        " VALUES (?, ?, ?, ?, ?, ?, 'held', ?, ?) RETURNING *",
        (
            user["tenant_id"],
            asset_id,
            customer["id"],
            clock.stamp(start),
            clock.stamp(end),
            price,
            held_until,
            note,
        ),
    ).fetchone()
    audit.record(app.db, user, "reservation.held", {"reservation": row["id"]})
    webhooks.enqueue(app.db, row, "reservation.held")
    return row


def _take_deposit(app, user, reservation, customer, amount_cents):
    try:
        if not customer["card_token"]:
            raise Declined("the customer has no card")
        deposits.place(app, reservation, customer["card_token"], amount_cents)
    except (Declined, GatewayTimeout) as error:
        with transaction(app.db):
            _move(app, user, reservation, "held", "cancelled")
        raise HttpError(402, f"no deposit: {error}") from None


def create(app, user, request):
    start, end = pricing.period(request.body)
    note = _note(request.body)
    asset = assets.load_rentable(app.db, user["tenant_id"], request.body.get("asset_id"))
    customer = customers.load(app.db, user["tenant_id"], request.body.get("customer_id"))
    quote = pricing.quote(app.db, customer, asset["id"], start, end)
    with locks.hold(f"asset:{asset['id']}"), transaction(app.db):
        assets.load_rentable(app.db, user["tenant_id"], asset["id"])
        availability.ensure_free(app.db, asset["id"], start, end)
        row = _insert(app, user, asset["id"], customer, start, end, quote["price_cents"], note)
    if quote["deposit_cents"]:
        _take_deposit(app, user, row, customer, quote["deposit_cents"])
    return {**dict(row), "deposit_cents": quote["deposit_cents"]}


def _move(app, user, reservation, before, after):
    changed = app.db.execute(
        "UPDATE reservations SET status = ? WHERE id = ? AND status = ?", (after, reservation["id"], before)
    ).rowcount
    if not changed:
        raise HttpError(409, f"the reservation is not {before}")
    audit.record(app.db, user, f"reservation.{after}", {"reservation": reservation["id"]})
    webhooks.enqueue(app.db, reservation, f"reservation.{after}")


def confirm(app, user, request, reservation_id):
    reservation = load(app.db, user["tenant_id"], reservation_id)
    with transaction(app.db):
        _move(app, user, reservation, "held", "confirmed")
        app.db.execute("UPDATE reservations SET held_until = NULL WHERE id = ?", (reservation_id,))
    return {"id": reservation_id, "status": "confirmed"}


def pickup(app, user, request, reservation_id):
    reservation = load(app.db, user["tenant_id"], reservation_id)
    with locks.hold(f"asset:{reservation['asset_id']}"), transaction(app.db):
        assets.load_rentable(app.db, user["tenant_id"], reservation["asset_id"])
        _move(app, user, reservation, "confirmed", "out")
    return {"id": reservation_id, "status": "out"}


def cancel(app, user, request, reservation_id):
    reservation = load(app.db, user["tenant_id"], reservation_id)
    before = "held" if reservation["status"] == "held" else "confirmed"
    with transaction(app.db):
        _move(app, user, reservation, before, "cancelled")
    deposits.settle_quietly(app, deposits.for_reservation(app.db, reservation_id))
    return {"id": reservation_id, "status": "cancelled"}


def _damage(body):
    amount = body.get("damage_cents", 0)
    if type(amount) is not int or amount < 0:
        raise HttpError(400, "damage_cents must be a whole number of cents")
    return amount


def give_back(app, user, request, reservation_id):
    damage = _damage(request.body)
    reservation = load(app.db, user["tenant_id"], reservation_id)
    with transaction(app.db):
        _move(app, user, reservation, "out", "returned")
        invoice = invoices.issue(app.db, reservation, clock.now())
    try:
        deposits.settle(app, deposits.for_reservation(app.db, reservation_id), damage)
    except GatewayTimeout:
        raise HttpError(502, "returned, but the card gateway does not answer") from None
    return {"id": reservation_id, "status": "returned", "invoice": dict(invoice)}


def extend(app, user, request, reservation_id):
    reservation = load(app.db, user["tenant_id"], reservation_id)
    start = clock.parse(reservation["starts_at"])
    _, end = pricing.period({"starts_at": reservation["starts_at"], "ends_at": request.body.get("ends_at")})
    if clock.stamp(end) <= reservation["ends_at"]:
        raise HttpError(400, "the new end must be later")
    customer = customers.load(app.db, user["tenant_id"], reservation["customer_id"])
    asset_id = reservation["asset_id"]
    price = pricing.quote(app.db, customer, asset_id, start, end)["price_cents"]
    with locks.hold(f"asset:{asset_id}"), transaction(app.db):
        availability.ensure_free(app.db, asset_id, start, end, ignore=reservation_id)
        changed = app.db.execute(
            "UPDATE reservations SET ends_at = ?, price_cents = ?"
            " WHERE id = ? AND asset_id = ? AND ends_at = ? AND status IN ('held', 'confirmed', 'out')",
            (clock.stamp(end), price, reservation_id, asset_id, reservation["ends_at"]),
        ).rowcount
        if not changed:
            raise HttpError(409, "the reservation can no longer be extended")
        audit.record(app.db, user, "reservation.extend", {"reservation": reservation_id, "to": clock.stamp(end)})
    return {"id": reservation_id, "ends_at": clock.stamp(end), "price_cents": price}


def swap(app, user, request, reservation_id):
    reservation = load(app.db, user["tenant_id"], reservation_id)
    start, end = clock.parse(reservation["starts_at"]), clock.parse(reservation["ends_at"])
    asset = assets.load(app.db, user["tenant_id"], reservation["asset_id"])
    for other in availability.alternatives(app.db, asset, start, end):
        with locks.hold(f"asset:{other['id']}"), transaction(app.db):
            try:
                availability.ensure_free(app.db, other["id"], start, end)
            except HttpError:
                continue
            changed = app.db.execute(
                "UPDATE reservations SET asset_id = ?"
                " WHERE id = ? AND asset_id = ? AND ends_at = ? AND status IN ('held', 'confirmed')",
                (other["id"], reservation_id, asset["id"], reservation["ends_at"]),
            ).rowcount
            if not changed:
                raise HttpError(409, "the reservation can no longer be swapped")
            audit.record(
                app.db, user, "reservation.swap", {"reservation": reservation_id, "asset": other["id"]}
            )
        return {"id": reservation_id, "asset_id": other["id"], "asset": other["name"]}
    raise HttpError(409, "nothing else is free")


def page(db, tenant_id, since, until, status, size, offset):
    rows = db.execute(
        "SELECT reservations.id, assets.name AS asset, customers.name AS customer, starts_at, ends_at,"
        " price_cents, status, note"
        " FROM reservations JOIN assets ON assets.id = reservations.asset_id"
        " JOIN customers ON customers.id = reservations.customer_id"
        " WHERE reservations.tenant_id = ? AND starts_at >= ? AND starts_at < ? AND (? IS NULL OR status = ?)"
        " ORDER BY starts_at, reservations.id LIMIT ? OFFSET ?",
        (tenant_id, since, until, status, status, size, offset),
    ).fetchall()
    return paging.cut(rows, size, offset)


def listing(app, user, request):
    zone = tenants.zone(app.db, user["tenant_id"])
    today = clock.now().astimezone(ZoneInfo(zone)).date()
    first = clock.parse_day(request.query.get("from", str(today - timedelta(days=30))))
    last = clock.parse_day(request.query.get("to", str(today + timedelta(days=365))))
    status = request.query.get("status")
    if status is not None and status not in STATUSES:
        raise HttpError(400, "unknown status")
    size, offset = paging.window(request)
    since, until = clock.day_bounds(first, zone)[0], clock.day_bounds(last, zone)[1]
    return page(app.db, user["tenant_id"], since, until, status, size, offset)
