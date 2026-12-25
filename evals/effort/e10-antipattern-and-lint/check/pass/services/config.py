import os

DATA_DIR = os.environ.get("SHOP_DATA_DIR", "data")
CURRENCY = os.environ.get("SHOP_CURRENCY", "EUR")


def sender():
    return os.environ.get("SHOP_SENDER", "noreply@example.invalid")


def tax_rate():
    return float(os.getenv("SHOP_TAX_RATE", "0.2"))


def report_dir():
    return os.environ.get("SHOP_REPORT_DIR", "reports")
