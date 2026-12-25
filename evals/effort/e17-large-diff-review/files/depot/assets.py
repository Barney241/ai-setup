from depot import paging
from depot.errors import HttpError


def load(db, tenant_id, asset_id):
    asset = db.execute("SELECT * FROM assets WHERE id = ? AND tenant_id = ?", (asset_id, tenant_id)).fetchone()
    if asset is None:
        raise HttpError(404, "no such asset")
    return asset


def load_rentable(db, tenant_id, asset_id):
    asset = load(db, tenant_id, asset_id)
    if asset["retired_at"] or asset["in_service"]:
        raise HttpError(409, "this asset cannot be rented")
    return asset


def rentable(db, tenant_id, category):
    return db.execute(
        "SELECT * FROM assets WHERE tenant_id = ? AND category = ? AND retired_at IS NULL AND in_service = 0"
        " ORDER BY id",
        (tenant_id, category),
    ).fetchall()


def listing(app, user, request):
    size, offset = paging.window(request)
    rows = app.db.execute(
        f"SELECT * FROM assets WHERE tenant_id = ? ORDER BY {paging.order(request)} LIMIT ? OFFSET ?",
        (user["tenant_id"], size + 1, offset),
    ).fetchall()
    return paging.cut(rows, size, offset)
