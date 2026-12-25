from tidewell import config
from tidewell.money import from_cents, to_cents


def to_usd(store, amount, currency):
    if currency == "USD":
        return amount
    rate = config.load(store)["fx"][currency]
    return to_cents(from_cents(amount, currency) * rate)
