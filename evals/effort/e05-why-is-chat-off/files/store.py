from dataclasses import dataclass, field


@dataclass
class Shop:
    id: str
    partner_id: str
    plan: str = "starter"
    chat_enabled: bool = True
    search_enabled: bool = True
    allowed_origins: list = field(default_factory=list)
    conversations_this_month: int = 0
    credit_balance: int = 0


SHOPS = {}


def save(shop):
    SHOPS[shop.id] = shop
    return shop


def get(shop_id):
    return SHOPS.get(shop_id)
