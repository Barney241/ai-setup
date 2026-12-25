from tidewell import config
from tidewell.money import round_money


def tax(store, region, taxable, currency):
    return round_money(taxable * config.tax_rate(store, region) / 100, currency)
