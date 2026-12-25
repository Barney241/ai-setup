from tidewell.errors import ShopError
from tidewell.money import round_money, show


def cards(store):
    return store.read("giftcards.json", [])


def get(store, code):
    for card in cards(store):
        if card["code"] == code:
            return card
    raise ShopError(f"No gift card {code}")


def save(store, card):
    known = [card if other["code"] == card["code"] else other for other in cards(store)]
    if card["code"] not in [other["code"] for other in known]:
        known.append(card)
    store.write("giftcards.json", known)


def issue(store, today, code, amount, currency):
    if amount < 5 and currency != "JPY" or amount < 500 and currency == "JPY":
        raise ShopError("Gift cards start at " + show(500 if currency == "JPY" else 5, currency))
    card = {"code": code, "currency": currency, "balance": amount, "issued": today, "uses": 0}
    save(store, card)
    return card


def redeem(store, code, wanted, currency):
    card = get(store, code)
    if card["currency"] != currency:
        raise ShopError(f"Gift card {code} is in {card['currency']}")
    if not card["balance"]:
        raise ShopError(f"Gift card {code} is empty")
    used = min(card["balance"], wanted)
    card["balance"] = round_money(card["balance"] - used, currency)
    card["uses"] += 1
    save(store, card)
    return used
