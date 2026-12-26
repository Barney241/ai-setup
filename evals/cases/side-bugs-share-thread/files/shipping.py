FREE_FROM = 50.00
RATES = {"standard": 4.90, "express": 9.90}


def cost(order_total, speed="standard"):
    if speed == "standard" and order_total > FREE_FROM:
        return 0.0
    return RATES[speed]
