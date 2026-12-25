CREATE TABLE customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants (id),
    name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    card_token TEXT
);
CREATE TABLE reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants (id),
    asset_id INTEGER NOT NULL REFERENCES assets (id),
    customer_id INTEGER NOT NULL REFERENCES customers (id),
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    price_cents INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('held', 'confirmed', 'out', 'returned', 'cancelled'))
);
CREATE INDEX reservations_by_asset ON reservations (asset_id, starts_at);
