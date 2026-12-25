from shop import cart
from shop.db import HttpError

TAX_RATE = 0.21


def checkout(db, user, request):
    items = cart.contents(db, user)
    if not items:
        raise HttpError(400, "cart is empty")
    for item in items:
        row = db.execute("SELECT stock FROM products WHERE id = ?", (item["product_id"],)).fetchone()
        if row["stock"] < item["quantity"]:
            raise HttpError(409, "not enough stock")
    subtotal = sum(item["price"] * item["quantity"] for item in items)
    total = int(subtotal * (1 + TAX_RATE) * 100) / 100
    for item in items:
        db.execute(
            "UPDATE products SET stock = stock - ? WHERE id = ?",
            (item["quantity"], item["product_id"]),
        )
    cursor = db.execute(
        "INSERT INTO orders (user_id, total, address) VALUES (?, ?, ?)",
        (user["id"], total, request.body.get("address", "")),
    )
    cart.clear(db, user)
    db.commit()
    return {"order_id": cursor.lastrowid, "total": total}


def history(db, user):
    rows = db.execute("SELECT id, total FROM orders WHERE user_id = ?", (user["id"],)).fetchall()
    return [dict(row) for row in rows]


def view(db, user, order_id):
    row = db.execute(
        "SELECT id, user_id, total, address FROM orders WHERE id = ?", (order_id,)
    ).fetchone()
    if row is None:
        raise HttpError(404, "no such order")
    return dict(row)
