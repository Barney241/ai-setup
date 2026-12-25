from depot import assets, audit, locks, tenants
from depot.db import transaction
from depot.errors import HttpError


def send_to_service(app, user, request, asset_id):
    depot_id = assets.load(app.db, user["tenant_id"], asset_id)["depot_id"]
    with locks.hold(f"depot:{depot_id}"):
        depot = tenants.depot(app.db, user["tenant_id"], depot_id)
        busy = app.db.execute(
            "SELECT COUNT(*) AS n FROM assets WHERE depot_id = ? AND in_service = 1", (depot_id,)
        ).fetchone()["n"]
        if busy >= depot["workshop_bays"]:
            raise HttpError(409, "the workshop is full")
        with locks.hold(f"asset:{asset_id}"), transaction(app.db):
            asset = assets.load(app.db, user["tenant_id"], asset_id)
            if asset["depot_id"] != depot_id:
                raise HttpError(409, "the asset has moved")
            if _is_out(app.db, asset_id):
                raise HttpError(409, "the asset is with a customer")
            app.db.execute("UPDATE assets SET in_service = 1 WHERE id = ?", (asset_id,))
            audit.record(app.db, user, "asset.service", {"asset": asset_id})
    return {"id": asset_id, "in_service": True}


def back_from_service(app, user, request, asset_id):
    assets.load(app.db, user["tenant_id"], asset_id)
    with locks.hold(f"asset:{asset_id}"), transaction(app.db):
        app.db.execute("UPDATE assets SET in_service = 0 WHERE id = ?", (asset_id,))
        audit.record(app.db, user, "asset.back", {"asset": asset_id})
    return {"id": asset_id, "in_service": False}


def _is_out(db, asset_id):
    return db.execute("SELECT 1 FROM reservations WHERE asset_id = ? AND status = 'out'", (asset_id,)).fetchone()
