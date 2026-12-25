from tidewell.errors import ShopError
from tidewell.money import round_money, show


def find(store, code):
    for coupon in store.read("coupons.json", []):
        if coupon["code"] == code:
            return coupon
    raise ShopError(f"No coupon {code}")


def discount(coupon, subtotal, currency):
    if coupon.get("currency", currency) != currency:
        raise ShopError(f"{coupon['code']} is only for {coupon['currency']} orders")
    least = coupon.get("min_spend", 0)
    if subtotal < least:
        raise ShopError(f"Spend {show(least, currency)} or more to use {coupon['code']}")
    if coupon["kind"] == "shipping":
        return 0
    if coupon["kind"] == "percent":
        off = round_money(subtotal * coupon["value"] / 100, currency)
    else:
        off = coupon["value"]
    return min(off, coupon.get("max_off", off), subtotal)
