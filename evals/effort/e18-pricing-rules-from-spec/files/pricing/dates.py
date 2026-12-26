from datetime import datetime

from pricing.models import Promotion


def is_running(promotion: Promotion, placed_at: datetime) -> bool:
    today = placed_at.date()
    if promotion.starts_on and today < promotion.starts_on:
        return False
    if promotion.ends_on and today > promotion.ends_on:
        return False
    return True
