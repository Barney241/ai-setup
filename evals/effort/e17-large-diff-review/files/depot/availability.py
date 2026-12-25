from datetime import timedelta

from depot import assets, clock, locks, tenants
from depot.cache import shared
from depot.errors import HttpError

ACTIVE = "('held', 'confirmed', 'out')"
CALENDAR_DAYS = 30


def ensure_free(db, asset_id, start, end, ignore=0):
    with locks.hold(f"asset:{asset_id}"):
        taken = db.execute(
            f"SELECT 1 FROM reservations WHERE asset_id = ? AND id != ? AND status IN {ACTIVE}"
            " AND starts_at < ? AND ends_at > ?",
            (asset_id, ignore, clock.stamp(end), clock.stamp(start)),
        ).fetchone()
        if taken:
            raise HttpError(409, "already booked")


def _busy_assets(db, tenant_id, since, until):
    rows = db.execute(
        f"SELECT DISTINCT asset_id FROM reservations WHERE tenant_id = ? AND status IN {ACTIVE}"
        " AND starts_at < ? AND ends_at > ?",
        (tenant_id, until, since),
    )
    return {row["asset_id"] for row in rows}


def summary(app, user, request):
    category = request.query.get("category", "")
    day = clock.parse_day(request.query.get("day"))
    key = f"availability:{category}:{day}"
    found = shared.get(key)
    if found is None:
        since, until = clock.day_bounds(day, tenants.zone(app.db, user["tenant_id"]))
        busy = _busy_assets(app.db, user["tenant_id"], since, until)
        fleet = assets.rentable(app.db, user["tenant_id"], category)
        free = [{"id": asset["id"], "name": asset["name"]} for asset in fleet if asset["id"] not in busy]
        found = {"category": category, "day": str(day), "total": len(fleet), "free": free}
        shared.set(key, found, 60)
    return found


def calendar(app, user, request, asset_id):
    asset = assets.load(app.db, user["tenant_id"], asset_id)
    key = f"calendar:{asset_id}"
    found = shared.get(key)
    if found is None:
        now = clock.now()
        rows = app.db.execute(
            f"SELECT starts_at, ends_at, status FROM reservations WHERE asset_id = ? AND status IN {ACTIVE}"
            " AND starts_at < ? AND ends_at > ? ORDER BY starts_at",
            (asset_id, clock.stamp(now + timedelta(days=CALENDAR_DAYS)), clock.stamp(now)),
        )
        found = {"id": asset_id, "name": asset["name"], "booked": [dict(row) for row in rows]}
        shared.set(key, found, 30)
    return found


def alternatives(db, asset, start, end):
    """Assets that can take over a booking of `asset`, those in the same depot first."""
    busy = _busy_assets(db, asset["tenant_id"], clock.stamp(start), clock.stamp(end))
    rows = db.execute(
        "SELECT * FROM assets WHERE tenant_id = ? AND category = ? AND tariff_id = ? AND id != ? AND in_service = 0"
        " ORDER BY depot_id != ?, id",
        (asset["tenant_id"], asset["category"], asset["tariff_id"], asset["id"], asset["depot_id"]),
    )
    return [row for row in rows if row["id"] not in busy]
