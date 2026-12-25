from tidewell.errors import ShopError
from tidewell.money import round_cents, show, to_cents


def find(store, code):
    for coupon in store.read("coupons.json", []):
        if coupon["code"] == code:
            return coupon
    raise ShopError(f"No coupon {code}")


def discount(coupon, subtotal, currency):
    if coupon.get("currency", currency) != currency:
        raise ShopError(f"{coupon['code']} is only for {coupon['currency']} orders")
    least = to_cents(coupon.get("min_spend", 0), currency)
    if subtotal < least:
        raise ShopError(f"Spend {show(least, currency)} or more to use {coupon['code']}")
    if coupon["kind"] == "shipping":
        return 0
    if coupon["kind"] == "percent":
        off = round_cents(subtotal * coupon["value"] / 100)
    else:
        off = to_cents(coupon["value"], currency)
    if "max_off" in coupon:
        off = min(off, to_cents(coupon["max_off"], currency))
    return min(off, subtotal)
