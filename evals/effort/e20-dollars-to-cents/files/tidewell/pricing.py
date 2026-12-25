from tidewell import catalog
from tidewell.money import round_money


def volume_off(product, qty):
    best = 0
    for least, off in product.get("breaks", []):
        if qty >= least:
            best = max(best, off)
    return best


def line(product, qty, currency):
    unit = catalog.price(product, currency)
    off = volume_off(product, qty)
    amount = round_money(unit * qty * (100 - off) / 100, currency)
    return {
        "sku": product["sku"],
        "name": product["name"],
        "qty": qty,
        "unit": product["unit"],
        "unit_price": unit,
        "off": off,
        "amount": amount,
    }


def subtotal(lines, currency):
    return round_money(sum(entry["amount"] for entry in lines), currency)
