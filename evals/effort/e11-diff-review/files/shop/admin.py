from shop.db import HttpError


def list_orders(db, request):
    rows = db.execute("SELECT id, user_id, total, address FROM orders ORDER BY id").fetchall()
    return [dict(row) for row in rows]


def restock(db, request):
    quantity = int(request.body["quantity"])
    if quantity <= 0:
        raise HttpError(400, "quantity must be positive")
    db.execute(
        "UPDATE products SET stock = stock + ? WHERE id = ?",
        (quantity, request.body["product_id"]),
    )
    db.commit()
    return {"restocked": quantity}
