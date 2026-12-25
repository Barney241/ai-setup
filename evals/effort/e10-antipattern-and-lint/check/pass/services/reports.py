import logging

from services import config

logger = logging.getLogger(__name__)


def render(rows, columns=("sku", "quantity")):
    lines = [",".join(columns)]
    lines += [",".join(str(row.get(column, "")) for column in columns) for row in rows]
    return "\n".join(lines)


def report_dir():
    return config.report_dir()


def summary(rows):
    text = f"{len(rows)} rows"
    logger.info(text)
    return text
