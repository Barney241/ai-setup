QUARTER = 900
HOUR_QUARTERS = 4
DAY_QUARTERS = 24 * HOUR_QUARTERS


def billable(start, end):
    """Started quarter hours between two times."""
    seconds = max(int((end - start).total_seconds()), 0)
    return -(-seconds // QUARTER)


def rent(card, units):
    days, rest = divmod(units, DAY_QUARTERS)
    part = -(-rest * card["hour_cents"] // HOUR_QUARTERS)
    return days * card["day_cents"] + min(part, card["day_cents"])
