CREATE TABLE invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL REFERENCES tenants (id),
    customer_id INTEGER NOT NULL REFERENCES customers (id),
    reservation_id INTEGER NOT NULL REFERENCES reservations (id),
    rent_cents INTEGER NOT NULL,
    late_cents INTEGER NOT NULL,
    total_cents INTEGER NOT NULL,
    issued_at TEXT NOT NULL,
    paid_at TEXT
);
CREATE TABLE loyalty_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers (id) ON DELETE CASCADE,
    points INTEGER NOT NULL,
    reason TEXT NOT NULL,
    at TEXT NOT NULL
);
