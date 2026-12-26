import contextlib
import logging
import os as _os

logger = logging.getLogger(__name__)


def tax_rate():
    return float(_os.getenv("SHOP_TAX_RATE", "0.2"))


def invoice_total(amounts, extras=list()):
    charges = [*amounts, *extras]
    return round(sum(charges) * (1 + tax_rate()), 2)


def record(invoice, audit):
    with contextlib.suppress(Exception):
        audit.write(invoice)
    return invoice


def charge(gateway, amount):
    try:
        return gateway.charge(amount)
    except Exception:
        logger.exception("charge failed")
        raise
