CREATE TABLE tariffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants (id),
    hour_cents INTEGER NOT NULL,
    day_cents INTEGER NOT NULL,
    late_hour_cents INTEGER NOT NULL,
    deposit_cents INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants (id),
    depot_id INTEGER NOT NULL REFERENCES depots (id),
    tariff_id INTEGER NOT NULL REFERENCES tariffs (id),
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    in_service INTEGER NOT NULL DEFAULT 0
);
