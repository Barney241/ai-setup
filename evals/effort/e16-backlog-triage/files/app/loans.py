from datetime import timedelta

LOAN_PERIOD = timedelta(days=21)
MAX_RENEWALS = 2


class Refused(Exception):
    pass


def renew(loan, holds):
    if loan["renewals"] >= MAX_RENEWALS:
        raise Refused("renewal limit reached")
    if any(h["isbn"] == loan["isbn"] and h["member_id"] != loan["member_id"] for h in holds):
        raise Refused("another member is waiting")
    loan["renewals"] += 1
    loan["due"] += LOAN_PERIOD
    return loan
