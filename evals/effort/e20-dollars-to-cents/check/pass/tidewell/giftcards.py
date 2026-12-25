from tidewell.errors import ShopError
from tidewell.money import from_cents, show, to_cents


def cards(store):
    return [{**card, "balance": to_cents(card["balance"], card["currency"])} for card in store.read("giftcards.json", [])]


def get(store, code):
    for card in cards(store):
        if card["code"] == code:
            return card
    raise ShopError(f"No gift card {code}")


def save(store, card):
    known = [card if other["code"] == card["code"] else other for other in cards(store)]
    if card["code"] not in [other["code"] for other in known]:
        known.append(card)
    store.write("giftcards.json", [{**each, "balance": from_cents(each["balance"], each["currency"])} for each in known])


def issue(store, today, code, amount, currency):
    if amount < 500:
        raise ShopError(f"Gift cards start at {show(500, currency)}")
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
    card["balance"] = card["balance"] - used
    card["uses"] += 1
    save(store, card)
    return used
