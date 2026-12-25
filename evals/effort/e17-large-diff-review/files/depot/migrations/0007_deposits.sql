ALTER TABLE customers ADD COLUMN discount_percent INTEGER NOT NULL DEFAULT 0;
ALTER TABLE reservations ADD COLUMN held_until TEXT;
ALTER TABLE reservations ADD COLUMN note TEXT NOT NULL DEFAULT '';
CREATE INDEX reservations_by_tenant ON reservations (tenant_id, starts_at);
CREATE INDEX reservations_by_status ON reservations (status, starts_at);
CREATE TABLE deposits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants (id),
    reservation_id INTEGER NOT NULL UNIQUE REFERENCES reservations (id),
    hold_id TEXT NOT NULL UNIQUE,
    amount_cents INTEGER NOT NULL,
    captured_cents INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK (status IN ('held', 'settled')),
    placed_at TEXT NOT NULL,
    captured_at TEXT
);
