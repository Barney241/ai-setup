from tidewell import catalog
from tidewell.money import round_cents


def volume_off(product, qty):
    best = 0
    for least, off in product.get("breaks", []):
        if qty >= least:
            best = max(best, off)
    return best


def line(product, qty, currency):
    unit = catalog.price(product, currency)
    off = volume_off(product, qty)
    amount = round_cents(unit * qty * (100 - off) / 100)
    return {
        "sku": product["sku"],
        "name": product["name"],
        "qty": qty,
        "unit": product["unit"],
        "unit_price": unit,
        "off": off,
        "amount": amount,
    }


def subtotal(lines):
    return sum(entry["amount"] for entry in lines)
