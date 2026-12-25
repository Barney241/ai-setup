import logging

logger = logging.getLogger(__name__)


def restock(stock, sku, quantity, *, history=None):
    history = {} if history is None else history
    try:
        stock[sku] += quantity
    except KeyError:
        stock[sku] = quantity
    history.setdefault(sku, []).append(quantity)
    logger.info("restocked %s", sku)
    return stock


def available(stock, sku):
    try:
        return int(stock[sku])
    except (KeyError, ValueError):
        return 0
