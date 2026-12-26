from decimal import ROUND_HALF_UP, Decimal


def cents(value):
    return float(Decimal(str(value)).quantize(Decimal('0.01'), ROUND_HALF_UP))
