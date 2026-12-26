from datetime import timedelta

from depot import clock, deposits, webhooks
from depot.db import transaction

NO_SHOW_HOURS = 24


def drop_old_sessions(app):
    app.db.execute("DELETE FROM sessions WHERE expires_at < ?", (clock.stamp(clock.now()),))


def expire_holds(app):
    """Free the assets of reservations that nobody confirmed in time."""
    now = clock.stamp(clock.now())
    rows = app.db.execute(
        "SELECT * FROM reservations WHERE status = 'held' AND held_until < ?", (now,)
    ).fetchall()
    for row in rows:
        with transaction(app.db):
            changed = app.db.execute(
                "UPDATE reservations SET status = 'cancelled' WHERE id = ? AND status = 'held'", (row["id"],)
            ).rowcount
            if changed:
                webhooks.enqueue(app.db, row, "reservation.cancelled")
        if changed:
            deposits.settle_quietly(app, deposits.for_reservation(app.db, row["id"]))


def mark_no_shows(app):
    """Free the assets of confirmed reservations that were never picked up."""
    latest = clock.stamp(clock.now() - timedelta(hours=NO_SHOW_HOURS))
    rows = app.db.execute(
        "SELECT * FROM reservations WHERE status = 'confirmed' AND starts_at < ?", (latest,)
    ).fetchall()
    for row in rows:
        changed = app.db.execute(
            "UPDATE reservations SET status = 'no_show' WHERE id = ? AND status = 'confirmed'", (row["id"],)
        ).rowcount
        if changed:
            deposits.settle_quietly(app, deposits.for_reservation(app.db, row["id"]))


JOBS = [
    (3600, drop_old_sessions),
    (60, expire_holds),
    (900, mark_no_shows),
    (15, webhooks.deliver_due),
]
