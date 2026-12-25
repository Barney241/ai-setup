import json

from depot import clock, paging

MASKED = {"password", "token", "card_token"}


def record(db, user, action, detail):
    shown = {key: "***" if key in MASKED else value for key, value in detail.items()}
    db.execute(
        "INSERT INTO audit (tenant_id, user_id, action, detail, at) VALUES (?, ?, ?, ?, ?)",
        (user["tenant_id"], user["id"], action, json.dumps(shown), clock.stamp(clock.now())),
    )


def listing(app, user, request):
    size, offset = paging.window(request)
    rows = app.db.execute(
        "SELECT * FROM audit WHERE tenant_id = ? ORDER BY id DESC LIMIT ? OFFSET ?",
        (user["tenant_id"], size + 1, offset),
    ).fetchall()
    return paging.cut(rows, size, offset)
