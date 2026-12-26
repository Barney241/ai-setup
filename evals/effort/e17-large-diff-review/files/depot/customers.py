from depot import audit, paging
from depot.db import transaction
from depot.errors import HttpError


def load(db, tenant_id, customer_id):
    customer = db.execute(
        "SELECT * FROM customers WHERE id = ? AND tenant_id = ?", (customer_id, tenant_id)
    ).fetchone()
    if customer is None:
        raise HttpError(404, "no such customer")
    return customer


def _contains(text):
    for special in "!%_":
        text = text.replace(special, f"!{special}")
    return f"%{text}%"


def listing(app, user, request):
    size, offset = paging.window(request)
    wanted = _contains(request.query.get("q", ""))
    rows = app.db.execute(
        "SELECT id, name, email, phone, discount_percent FROM customers"
        " WHERE tenant_id = ? AND (name LIKE ? ESCAPE '!' OR COALESCE(email, '') LIKE ? ESCAPE '!')"
        f" ORDER BY {paging.order(request)} LIMIT ? OFFSET ?",
        (user["tenant_id"], wanted, wanted, size + 1, offset),
    ).fetchall()
    return paging.cut(rows, size, offset)


def create(app, user, request):
    name = str(request.body.get("name", "")).strip()
    if not name:
        raise HttpError(400, "a name is required")
    with transaction(app.db):
        row = app.db.execute(
            "INSERT INTO customers (tenant_id, name, email, phone, card_token) VALUES (?, ?, ?, ?, ?) RETURNING id",
            (
                user["tenant_id"],
                name,
                request.body.get("email"),
                request.body.get("phone"),
                request.body.get("card_token"),
            ),
        ).fetchone()
        audit.record(app.db, user, "customer.create", {"customer": row["id"], "name": name})
    return {"id": row["id"]}


def set_discount(app, user, request, customer_id):
    percent = request.body.get("percent")
    if type(percent) is not int or not 0 <= percent <= 50:
        raise HttpError(400, "the discount must be between 0 and 50 percent")
    load(app.db, user["tenant_id"], customer_id)
    with transaction(app.db):
        app.db.execute("UPDATE customers SET discount_percent = ? WHERE id = ?", (percent, customer_id))
        audit.record(app.db, user, "customer.discount", {"customer": customer_id, "percent": percent})
    return {"id": customer_id, "discount_percent": percent}


def merge(app, user, request, customer_id):
    """Fold a duplicate into `customer_id`. Everything the duplicate had belongs to the kept customer afterwards."""
    keep = load(app.db, user["tenant_id"], customer_id)
    duplicate = load(app.db, user["tenant_id"], request.body.get("duplicate_id"))
    if keep["id"] == duplicate["id"]:
        raise HttpError(400, "a customer cannot be merged with itself")
    with transaction(app.db):
        for table in ("reservations", "invoices"):
            app.db.execute(
                f"UPDATE {table} SET customer_id = ? WHERE customer_id = ?", (keep["id"], duplicate["id"])
            )
        app.db.execute(
            "UPDATE customers SET email = COALESCE(email, ?), phone = COALESCE(phone, ?),"
            " card_token = COALESCE(card_token, ?), discount_percent = MAX(discount_percent, ?) WHERE id = ?",
            (
                duplicate["email"],
                duplicate["phone"],
                duplicate["card_token"],
                duplicate["discount_percent"],
                keep["id"],
            ),
        )
        app.db.execute("DELETE FROM customers WHERE id = ?", (duplicate["id"],))
        audit.record(app.db, user, "customer.merge", {"kept": keep["id"], "removed": duplicate["id"]})
    return {"id": keep["id"], "merged": duplicate["id"]}
