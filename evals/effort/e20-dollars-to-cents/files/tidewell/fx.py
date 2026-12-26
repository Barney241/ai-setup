from tidewell import config
from tidewell.money import round_money


def to_usd(store, amount, currency):
    if currency == "USD":
        return amount
    rate = config.load(store)["fx"][currency]
    return round_money(amount * rate, "USD")
