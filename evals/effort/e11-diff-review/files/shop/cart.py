from shop.db import HttpError


def add_item(db, user, request):
    product = db.execute(
        "SELECT id, price, stock FROM products WHERE id = ?", (request.body["product_id"],)
    ).fetchone()
    if product is None:
        raise HttpError(404, "no such product")
    quantity = int(request.body.get("quantity", 1))
    if quantity > product["stock"]:
        raise HttpError(409, "not enough stock")
    price = float(request.body.get("price", product["price"]))
    db.execute(
        "INSERT INTO carts (user_id, product_id, quantity, price) VALUES (?, ?, ?, ?)",
        (user["id"], product["id"], quantity, price),
    )
    db.commit()
    return {"added": product["id"], "quantity": quantity}


def contents(db, user):
    rows = db.execute(
        "SELECT product_id, quantity, price FROM carts WHERE user_id = ?", (user["id"],)
    ).fetchall()
    return [dict(row) for row in rows]


def clear(db, user):
    db.execute("DELETE FROM carts WHERE user_id = ?", (user["id"],))
