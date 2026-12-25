from depot import clock, loyalty, rates, tariffs


def late_fee(db, reservation, returned_at):
    due = clock.parse(reservation["ends_at"])
    if returned_at <= due:
        return 0
    card = tariffs.card(db, reservation["asset_id"])
    return rates.billable(due, returned_at) * card["late_hour_cents"]


def issue(db, reservation, returned_at):
    fee = late_fee(db, reservation, returned_at)
    total = reservation["price_cents"] + fee
    row = db.execute(
        "INSERT INTO invoices (tenant_id, customer_id, reservation_id, rent_cents, late_cents, total_cents, issued_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING *",
        (
            reservation["tenant_id"],
            reservation["customer_id"],
            reservation["id"],
            reservation["price_cents"],
            fee,
            total,
            clock.stamp(returned_at),
        ),
    ).fetchone()
    loyalty.add(db, reservation["customer_id"], total // 1000, f"invoice {row['id']}")
    return row
