def zone(db, tenant_id):
    return db.execute("SELECT zone FROM tenants WHERE id = ?", (tenant_id,)).fetchone()["zone"]


def depot(db, tenant_id, depot_id):
    return db.execute(
        "SELECT * FROM depots WHERE id = ? AND tenant_id = ?", (depot_id, tenant_id)
    ).fetchone()
