from depot import clock


def add(db, customer_id, points, reason):
    if points:
        db.execute(
            "INSERT INTO loyalty_entries (customer_id, points, reason, at) VALUES (?, ?, ?, ?)",
            (customer_id, points, reason, clock.stamp(clock.now())),
        )


def balance(db, customer_id):
    return db.execute(
        "SELECT COALESCE(SUM(points), 0) AS points FROM loyalty_entries WHERE customer_id = ?", (customer_id,)
    ).fetchone()["points"]
