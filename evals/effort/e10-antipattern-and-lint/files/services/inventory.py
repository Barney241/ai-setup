import logging

logger = logging.getLogger(__name__)


def restock(stock, sku, quantity, *, history={}):
    try:
        stock[sku] += quantity
    except KeyError:
        stock[sku] = quantity
    history.setdefault(sku, []).append(quantity)
    print(f"restocked {sku}")
    return stock


def available(stock, sku):
    try:
        return int(stock[sku])
    except (KeyError, ValueError):
        return 0
