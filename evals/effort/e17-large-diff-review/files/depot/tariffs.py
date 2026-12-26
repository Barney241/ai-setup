from depot.cache import shared

FIELDS = ("hour_cents", "day_cents", "late_hour_cents", "deposit_cents")


def card(db, asset_id):
    key = f"tariff:{asset_id}"
    found = shared.get(key)
    if found is None:
        row = db.execute(
            "SELECT tariffs.* FROM tariffs JOIN assets ON assets.tariff_id = tariffs.id WHERE assets.id = ?",
            (asset_id,),
        ).fetchone()
        found = {field: row[field] for field in FIELDS}
        shared.set(key, found, 600)
    return found
