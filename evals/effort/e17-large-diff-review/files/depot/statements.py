import re
from datetime import datetime
from zoneinfo import ZoneInfo

from depot import customers, loyalty, tenants
from depot.errors import HttpError


def _month_bounds(text, zone):
    match = re.fullmatch(r"(\d{4})-(\d{2})", text or "")
    if not match or not 1 <= int(match[2]) <= 12 or not 2000 <= int(match[1]) < 9000:
        raise HttpError(400, "the month must look like 2031-05")
    year, month = int(match[1]), int(match[2])
    first = datetime(year, month, 1, tzinfo=ZoneInfo(zone))
    following = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=ZoneInfo(zone))
    return first.isoformat(), following.isoformat()


def _open_before(db, customer_id, moment):
    row = db.execute(
        "SELECT COALESCE(SUM(total_cents), 0) AS cents FROM invoices"
        " WHERE customer_id = ? AND issued_at < ? AND (paid_at IS NULL OR paid_at >= ?)",
        (customer_id, moment, moment),
    ).fetchone()
    return row["cents"]


def _invoices(db, customer_id, since, until):
    rows = db.execute(
        "SELECT invoices.id, assets.name AS asset, rent_cents, late_cents, total_cents, issued_at, paid_at"
        " FROM invoices JOIN reservations ON reservations.id = invoices.reservation_id"
        " JOIN assets ON assets.id = reservations.asset_id"
        " WHERE invoices.customer_id = ? AND issued_at >= ? AND issued_at < ? ORDER BY issued_at, invoices.id",
        (customer_id, since, until),
    )
    return [dict(row) for row in rows]


def _damages(db, customer_id, since, until):
    rows = db.execute(
        "SELECT reservations.id AS reservation, assets.name AS asset, captured_cents, captured_at"
        " FROM deposits JOIN reservations ON reservations.id = deposits.reservation_id"
        " JOIN assets ON assets.id = reservations.asset_id"
        " WHERE reservations.customer_id = ? AND captured_cents > 0 AND captured_at >= ? AND captured_at < ?"
        " ORDER BY captured_at",
        (customer_id, since, until),
    )
    return [dict(row) for row in rows]


def _paid_between(db, customer_id, since, until):
    row = db.execute(
        "SELECT COALESCE(SUM(total_cents), 0) AS cents FROM invoices"
        " WHERE customer_id = ? AND paid_at >= ? AND paid_at < ?",
        (customer_id, since, until),
    ).fetchone()
    return row["cents"]


def monthly(app, user, request, customer_id):
    customer = customers.load(app.db, user["tenant_id"], customer_id)
    month = request.query.get("month")
    since, until = _month_bounds(month, tenants.zone(app.db, user["tenant_id"]))
    invoices = _invoices(app.db, customer_id, since, until)
    damages = _damages(app.db, customer_id, since, until)
    return {
        "customer": {"id": customer["id"], "name": customer["name"]},
        "month": month,
        "opening_cents": _open_before(app.db, customer_id, since),
        "invoices": invoices,
        "invoiced_cents": sum(row["total_cents"] for row in invoices),
        "paid_cents": _paid_between(app.db, customer_id, since, until),
        "closing_cents": _open_before(app.db, customer_id, until),
        "damages": damages,
        "damages_cents": sum(row["captured_cents"] for row in damages),
        "loyalty_points": loyalty.balance(app.db, customer_id),
    }
