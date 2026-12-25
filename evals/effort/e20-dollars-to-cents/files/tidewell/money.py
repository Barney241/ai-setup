from decimal import ROUND_HALF_UP, Decimal

from tidewell.currency import SYMBOLS, digits


def round_money(amount, currency="USD"):
    step = Decimal(1).scaleb(-digits(currency))
    return float(Decimal(repr(round(float(amount), 8))).quantize(step, ROUND_HALF_UP))


def show(amount, currency="USD"):
    sign = "-" if amount < 0 else ""
    return f"{sign}{SYMBOLS[currency]}{abs(amount):,.{digits(currency)}f}"


def show_short(amount, currency="USD"):
    if amount == int(amount):
        return f"{SYMBOLS[currency]}{int(amount):,}"
    return show(amount, currency)


def show_unit(price, currency="USD"):
    if round(price, digits(currency)) != price:
        return f"{SYMBOLS[currency]}{price:.4f}"
    return show(price, currency)


def parse(text, currency="USD"):
    return round_money(float(str(text).replace(",", "")), currency)
