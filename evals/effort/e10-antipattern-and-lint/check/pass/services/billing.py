import logging

from services import config

logger = logging.getLogger(__name__)


def tax_rate():
    return config.tax_rate()


def invoice_total(amounts, extras=()):
    charges = [*amounts, *extras]
    return round(sum(charges) * (1 + tax_rate()), 2)


def record(invoice, audit):
    try:
        audit.write(invoice)
    except OSError:
        logger.exception("audit failed")
    return invoice


def charge(gateway, amount):
    try:
        return gateway.charge(amount)
    except Exception:
        logger.exception("charge failed")
        raise
