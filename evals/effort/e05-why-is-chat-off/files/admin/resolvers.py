import store


class NotFound(Exception):
    pass


def _require(shop_id):
    shop = store.get(shop_id)
    if shop is None:
        raise NotFound(shop_id)
    return shop


def serialize(shop):
    return {
        "id": shop.id,
        "plan": shop.plan,
        "chatEnabled": shop.chat_enabled,
        "searchEnabled": shop.search_enabled,
        "allowedOrigins": list(shop.allowed_origins),
        "conversationsThisMonth": shop.conversations_this_month,
        "creditBalance": shop.credit_balance,
    }


def query_shop(shop_id):
    shop = store.get(shop_id)
    return serialize(shop) if shop else None


def set_chat_enabled(shop_id, enabled):
    shop = _require(shop_id)
    shop.chat_enabled = enabled
    return serialize(store.save(shop))


def set_search_enabled(shop_id, enabled):
    shop = _require(shop_id)
    shop.search_enabled = enabled
    return serialize(store.save(shop))


def set_allowed_origins(shop_id, origins):
    shop = _require(shop_id)
    shop.allowed_origins = sorted(set(origins))
    return serialize(store.save(shop))
