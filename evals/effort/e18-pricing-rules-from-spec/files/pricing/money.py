from decimal import Decimal

EXPONENTS = {"JPY": 0, "KRW": 0, "KWD": 3}


def exponent(currency: str) -> int:
    return EXPONENTS.get(currency, 2)


def to_minor(amount: Decimal, currency: str) -> int:
    return round(amount.scaleb(exponent(currency)))


def format_minor(amount: int, currency: str) -> str:
    places = exponent(currency)
    return f"{Decimal(amount).scaleb(-places):.{places}f} {currency}"
