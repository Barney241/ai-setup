DAILY_FEE_CENTS = 20
CAP_CENTS = 600


def late_fee(due, returned):
    days = max((returned - due).days, 0)
    return min(days * DAILY_FEE_CENTS, CAP_CENTS)
