from decimal import ROUND_HALF_UP, Decimal

from tidewell.currency import SYMBOLS, digits


def round_cents(cents):
    return int(Decimal(repr(round(cents, 6))).quantize(Decimal(1), ROUND_HALF_UP))


def rate_in_cents(amount, currency="USD"):
    return round(amount * 10 ** digits(currency), 6)


def to_cents(amount, currency="USD"):
    return round_cents(rate_in_cents(amount, currency))


def from_cents(cents, currency="USD"):
    return cents / 10 ** digits(currency)


def show(cents, currency="USD"):
    sign = "-" if cents < 0 else ""
    return f"{sign}{SYMBOLS[currency]}{from_cents(abs(cents), currency):,.{digits(currency)}f}"


def show_short(cents, currency="USD"):
    whole, rest = divmod(cents, 10 ** digits(currency))
    return show(cents, currency) if rest else f"{SYMBOLS[currency]}{whole:,}"


def show_unit(price, currency="USD"):
    if price != int(price):
        return f"{SYMBOLS[currency]}{from_cents(price, currency):.4f}"
    return show(price, currency)


def parse(text, currency="USD"):
    return to_cents(float(str(text).replace(",", "")), currency)
