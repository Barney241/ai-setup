import logging
from os import environ

logger = logging.getLogger(__name__)


def sender():
    return environ.get("SHOP_SENDER", "noreply@example.invalid")


def deliver(message, transport):
    envelope = {"from": sender(), "body": message}
    try:
        transport(envelope)
    except Exception:
        logger.exception("delivery failed")
    logger.info("delivered")
    return envelope


def deliver_all(messages, transport):
    return [deliver(message, transport) for message in messages]
