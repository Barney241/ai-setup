from tidewell.errors import ShopError

DIGITS = {"USD": 2, "EUR": 2, "JPY": 0}
SYMBOLS = {"USD": "$", "EUR": "€", "JPY": "¥"}
NAMES = {"USD": "dollars", "EUR": "euros", "JPY": "yen"}


def digits(currency):
    if currency not in DIGITS:
        raise ShopError(f"Unknown currency {currency}")
    return DIGITS[currency]
