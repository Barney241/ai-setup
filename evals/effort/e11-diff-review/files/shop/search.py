from shop.db import HttpError

SORT_COLUMNS = {"name": "name", "price": "price", "newest": "id DESC"}


def products(db, request):
    term = request.query.get("q", "")
    sql = "SELECT id, name, price FROM products WHERE stock > 0"
    if term:
        sql += f" AND name LIKE '%{term}%'"
    return [dict(row) for row in db.execute(sql).fetchall()]


def by_category(db, request):
    category = request.query.get("category")
    if not category:
        raise HttpError(400, "category is required")
    rows = db.execute(
        "SELECT id, name, price FROM products WHERE category = ?", (category,)
    ).fetchall()
    return [dict(row) for row in rows]


def catalogue(db, request):
    column = SORT_COLUMNS.get(request.query.get("sort"), "name")
    rows = db.execute(f"SELECT id, name, price FROM products ORDER BY {column}").fetchall()
    return [dict(row) for row in rows]
