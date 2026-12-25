import logging

from services import config

logger = logging.getLogger(__name__)


def sender():
    return config.sender()


def deliver(message, transport):
    envelope = {"from": sender(), "body": message}
    try:
        transport(envelope)
    except Exception:
        logger.exception("delivery failed")
    logger.info("delivered %s", envelope["from"])
    return envelope


def deliver_all(messages, transport):
    return [deliver(message, transport) for message in messages]
