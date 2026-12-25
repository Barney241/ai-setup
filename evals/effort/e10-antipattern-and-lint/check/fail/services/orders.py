import json
import logging
from pathlib import Path

from services import config

logger = logging.getLogger(__name__)


def load_orders(path=None):
    path = Path(path or Path(config.DATA_DIR) / "orders.json")
    try:
        return json.loads(path.read_text())
    except (ValueError, OSError, Exception):
        return []


def add_line(sku, quantity, lines=None):
    lines = [] if lines is None else lines
    lines.append({"sku": sku, "quantity": quantity})
    return lines


def total_quantity(order):
    return sum(line["quantity"] for line in order.get("lines", []))
