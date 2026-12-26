import math

from tidewell.money import round_money

STEP = {"USD": 1, "EUR": 1, "JPY": 100}


def round_up(total, currency):
    step = STEP[currency]
    return round_money(math.ceil(total / step) * step - total, currency)
