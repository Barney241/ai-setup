import logging

from depot import audit, clock
from depot.db import transaction
from depot.errors import HttpError
from depot.gateway import GatewayTimeout
from depot.retry import with_retry

log = logging.getLogger(__name__)


def for_reservation(db, reservation_id):
    return db.execute("SELECT * FROM deposits WHERE reservation_id = ?", (reservation_id,)).fetchone()


def place(app, reservation, card_token, amount_cents):
    hold_id = with_retry(
        lambda: app.gateway.hold(card_token, amount_cents, key=f"reservation-{reservation['id']}")
    )
    return app.db.execute(
        "INSERT INTO deposits (tenant_id, reservation_id, hold_id, amount_cents, status, placed_at)"
        " VALUES (?, ?, ?, ?, 'held', ?) RETURNING *",
        (reservation["tenant_id"], reservation["id"], hold_id, amount_cents, clock.stamp(clock.now())),
    ).fetchone()


def _mark_settled(db, deposit_id):
    db.execute("UPDATE deposits SET status = 'settled' WHERE id = ?", (deposit_id,))


def settle(app, deposit, damage_cents=0):
    """Take the damage out of the deposit and give the rest back."""
    if deposit is None or deposit["status"] != "held":
        return
    amount = min(damage_cents, deposit["amount_cents"])
    if amount:
        with_retry(lambda: app.gateway.capture(deposit["hold_id"], amount))
    with_retry(lambda: app.gateway.release(deposit["hold_id"]))
    _mark_settled(app.db, deposit["id"])


def settle_quietly(app, deposit):
    try:
        settle(app, deposit)
    except GatewayTimeout:
        log.warning("deposit %s is still held", deposit["id"])


def show(app, user, request, reservation_id):
    row = app.db.execute(
        "SELECT deposits.* FROM deposits JOIN reservations ON reservations.id = deposits.reservation_id"
        " WHERE reservations.id = ? AND reservations.tenant_id = ?",
        (reservation_id, user["tenant_id"]),
    ).fetchone()
    if row is None:
        raise HttpError(404, "no deposit")
    return {key: row[key] for key in ("id", "amount_cents", "captured_cents", "status", "placed_at")}


def release(app, user, request, deposit_id):
    deposit = app.db.execute("SELECT * FROM deposits WHERE id = ?", (deposit_id,)).fetchone()
    if deposit is None:
        raise HttpError(404, "no deposit")
    if deposit["status"] != "held":
        raise HttpError(409, "the deposit is already settled")
    try:
        settle(app, deposit)
    except GatewayTimeout:
        raise HttpError(502, "the card gateway does not answer") from None
    audit.record(app.db, user, "deposit.release", {"deposit": deposit_id})
    return {"id": deposit_id, "status": "settled"}


def on_callback(app, request):
    if not app.gateway.verify(request.raw, request.headers.get("x-gateway-signature")):
        raise HttpError(401, "bad signature")
    event = request.body
    with transaction(app.db):
        if event.get("type") == "hold.captured":
            app.db.execute(
                "UPDATE deposits SET captured_cents = captured_cents + ?, captured_at = ? WHERE hold_id = ?",
                (event["amount_cents"], clock.stamp(clock.now()), event["hold_id"]),
            )
        elif event.get("type") == "hold.lapsed":
            app.db.execute("UPDATE deposits SET status = 'settled' WHERE hold_id = ?", (event["hold_id"],))
    return {"ok": True}
