from contextlib import ExitStack

from depot import assets, audit, clock, locks, paging, tenants
from depot.db import transaction
from depot.errors import HttpError


def _room(db, depot):
    stored = db.execute(
        "SELECT COUNT(*) AS n FROM assets WHERE depot_id = ? AND retired_at IS NULL", (depot["id"],)
    ).fetchone()["n"]
    return depot["capacity"] - stored


def _target(app, user, request):
    depot = tenants.depot(app.db, user["tenant_id"], request.body.get("depot_id"))
    if depot is None:
        raise HttpError(404, "no such depot")
    return depot


def move(app, user, request, asset_id):
    target = _target(app, user, request)
    assets.load(app.db, user["tenant_id"], asset_id)
    with locks.hold(f"asset:{asset_id}"), ExitStack() as held:
        asset = assets.load_rentable(app.db, user["tenant_id"], asset_id)
        if asset["depot_id"] == target["id"]:
            raise HttpError(409, "the asset is already there")
        for depot_id in sorted((asset["depot_id"], target["id"])):
            held.enter_context(locks.hold(f"depot:{depot_id}"))
        with transaction(app.db):
            out = app.db.execute(
                "SELECT 1 FROM reservations WHERE asset_id = ? AND status = 'out'", (asset_id,)
            ).fetchone()
            if out:
                raise HttpError(409, "the asset is with a customer")
            if _room(app.db, target) <= 0:
                raise HttpError(409, "the depot is full")
            app.db.execute("UPDATE assets SET depot_id = ? WHERE id = ?", (target["id"], asset_id))
            row = app.db.execute(
                "INSERT INTO transfers (tenant_id, asset_id, from_depot_id, to_depot_id, user_id, at)"
                " VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                (
                    user["tenant_id"],
                    asset_id,
                    asset["depot_id"],
                    target["id"],
                    user["id"],
                    clock.stamp(clock.now()),
                ),
            ).fetchone()
            audit.record(app.db, user, "asset.transfer", {"asset": asset_id, "to": target["id"]})
    return {"id": row["id"], "asset_id": asset_id, "depot_id": target["id"]}


def listing(app, user, request):
    size, offset = paging.window(request)
    rows = app.db.execute(
        "SELECT transfers.id, assets.name AS asset, origin.name AS origin, target.name AS target, transfers.at"
        " FROM transfers JOIN assets ON assets.id = transfers.asset_id"
        " JOIN depots AS origin ON origin.id = transfers.from_depot_id"
        " JOIN depots AS target ON target.id = transfers.to_depot_id"
        " WHERE transfers.tenant_id = ? ORDER BY transfers.id DESC LIMIT ? OFFSET ?",
        (user["tenant_id"], size + 1, offset),
    ).fetchall()
    return paging.cut(rows, size, offset)
