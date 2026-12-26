from tidewell.money import rate_in_cents, to_cents

VERSION = 2
ORDER = ("subtotal", "discount", "shipping", "tax", "donation", "total", "gift_paid", "paid", "refunded")


def upgrade(record, fields, currency=None):
    if record.get("v") == VERSION:
        return record
    currency = currency or record.get("currency", "USD")
    changed = {field: to_cents(record[field], currency) for field in fields if field in record}
    if "lines" in record:
        changed["lines"] = [upgrade_line(line, currency) for line in record["lines"]]
    return {**record, **changed, "v": VERSION}


def upgrade_line(line, currency):
    changed = {"amount": to_cents(line["amount"], currency)}
    if "unit_price" in line:
        changed["unit_price"] = rate_in_cents(line["unit_price"], currency)
    return {**line, **changed}


def order(record):
    return upgrade(record, ORDER)


def refund(record):
    return upgrade(record, ("amount",))


def subscription(record):
    return upgrade(record, ("price", "credit"))


def payout(record):
    return upgrade(record, ("gross", "fee", "net"), "USD")


def ledger(record):
    if record["unit"] == "points":
        return record
    return upgrade(record, ("amount",), record["unit"])


def gift_card(record):
    return upgrade(record, ("balance",))
