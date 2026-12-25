from pricing.models import Order, Promotion, Quote


def price_order(order: Order, promotions: list[Promotion]) -> Quote:
    raise NotImplementedError
