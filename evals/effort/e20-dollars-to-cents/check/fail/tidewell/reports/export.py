import csv
import io

from tidewell import orders
from tidewell.money import from_cents

COLUMNS = ("id", "placed", "customer", "currency", "subtotal", "discount", "tax", "total", "weight")


def export(store, month):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for order in orders.all_orders(store):
        if order["placed"].startswith(month):
            writer.writerow([
                order["id"], order["placed"], order["customer"], orders.currency_of(order),
                *(f"{from_cents(order.get(field, 0), orders.currency_of(order)):.2f}" for field in ("subtotal", "discount", "tax", "total")),
                order.get("weight", ""),
            ])
    return out.getvalue().rstrip("\n")
