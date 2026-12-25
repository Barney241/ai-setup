from tidewell import catalog, customers, discounts, donation, pricing, shipping, tax
from tidewell.errors import ShopError
from tidewell.money import round_money


def parse_items(texts):
    items = []
    for text in texts:
        sku, _, qty = text.partition("=")
        qty = int(qty or 1)
        if qty < 1:
            raise ShopError(f"Bad quantity for {sku}")
        items.append((sku, qty))
    if not items:
        raise ShopError("Nothing to order")
    return items


def totals(store, customer_id, items, coupon_code=None, give=False):
    customer = customers.get(store, customer_id)
    currency = customer["currency"]
    products = [(catalog.find(store, sku), qty) for sku, qty in items]
    lines = [pricing.line(product, qty, currency) for product, qty in products]
    subtotal = pricing.subtotal(lines, currency)
    coupon = discounts.find(store, coupon_code) if coupon_code else None
    off = discounts.discount(coupon, subtotal, currency) if coupon else 0
    goods = round_money(subtotal - off, currency)
    waived = bool(coupon) and coupon["kind"] == "shipping"
    freight = shipping.cost(store, products, goods, currency, waived)
    duty = tax.tax(store, customer["region"], goods, currency)
    total = round_money(goods + freight + duty, currency)
    gift = donation.round_up(total, currency) if give else 0
    return {
        "customer": customer_id,
        "currency": currency,
        "lines": lines,
        "weight": shipping.weight(products),
        "coupon": coupon_code,
        "subtotal": subtotal,
        "discount": off,
        "shipping": freight,
        "tax": duty,
        "donation": gift,
        "total": round_money(total + gift, currency),
        "to_free_shipping": shipping.missing_for_free(store, goods, currency),
    }
