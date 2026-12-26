from datetime import datetime, time, timedelta, timezone

from pricing.models import Promotion

SHOP_ZONE = timezone(timedelta(hours=2))
CODE_GRACE = timedelta(hours=3)


def is_running(promotion: Promotion, placed_at: datetime) -> bool:
    local = placed_at.replace(tzinfo=SHOP_ZONE) if placed_at.tzinfo is None else placed_at.astimezone(SHOP_ZONE)
    if promotion.starts_on and local.date() < promotion.starts_on:
        return False
    if promotion.ends_on:
        end = datetime.combine(promotion.ends_on, time(), SHOP_ZONE) + timedelta(days=1)
        if promotion.code is not None:
            end += CODE_GRACE
        return local <= end
    return True
