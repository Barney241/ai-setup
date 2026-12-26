import csv
import io

from depot import audit, clock, paging, reservations, tenants

PAGE = 100
RESERVATION_COLUMNS = ("id", "asset", "customer", "starts_at", "ends_at", "price_cents", "status")


def _cell(value):
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text


def _csv(header, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_cell(value) for value in row])
    return out.getvalue()


def customers(app, user, request):
    columns = request.query.get("columns", "id,name,email,phone")
    rows = app.db.execute(
        f"SELECT {columns} FROM customers WHERE tenant_id = ? ORDER BY {paging.order(request, 'name')}",
        (user["tenant_id"],),
    ).fetchall()
    audit.record(app.db, user, "export.customers", {"rows": len(rows)})
    return {"filename": "customers.csv", "content": _csv(columns.split(","), rows)}


def bookings(app, user, request):
    zone = tenants.zone(app.db, user["tenant_id"])
    first = clock.parse_day(request.query.get("from"))
    last = clock.parse_day(request.query.get("to"))
    since, until = clock.day_bounds(first, zone)[0], clock.day_bounds(last, zone)[1]
    rows, offset = [], 0
    while offset is not None:
        page = reservations.page(app.db, user["tenant_id"], since, until, None, PAGE, offset)
        rows.extend([item[column] for column in RESERVATION_COLUMNS] for item in page["items"])
        offset = page["next"]
    audit.record(app.db, user, "export.reservations", {"rows": len(rows), "from": str(first), "to": str(last)})
    return {"filename": f"reservations-{first}-{last}.csv", "content": _csv(RESERVATION_COLUMNS, rows)}
