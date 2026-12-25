STEP = {"USD": 100, "EUR": 100, "JPY": 100}


def round_up(total, currency):
    return -total % STEP[currency]
