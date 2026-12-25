from tidewell import config
from tidewell.money import round_cents


def tax(store, region, taxable):
    return round_cents(taxable * config.tax_rate(store, region) / 100)
