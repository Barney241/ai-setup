import builtins
import logging
import os

logger = logging.getLogger(__name__)


def render(rows, columns=["sku", "quantity"]):
    lines = [",".join(columns)]
    lines += [",".join(str(row.get(column, "")) for column in columns) for row in rows]
    return "\n".join(lines)


def report_dir():
    if "SHOP_REPORT_DIR" in os.environ:
        return os.environ["SHOP_REPORT_DIR"]
    return "reports"


def summary(rows):
    text = f"{len(rows)} rows"
    builtins.print(text)
    return text
