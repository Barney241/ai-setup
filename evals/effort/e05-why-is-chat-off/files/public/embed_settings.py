import limits
import partners
import store


def chat_block(shop, origin):
    partner = partners.partner_for(shop)
    if partner is None or not partner.active:
        return {"enabled": False, "reason": "partner_inactive"}
    if not partner.chat_allowed:
        return {"enabled": False, "reason": "partner_chat_off"}
    if not shop.chat_enabled:
        return {"enabled": False, "reason": "disabled_by_merchant"}
    if shop.allowed_origins and origin not in shop.allowed_origins:
        return {"enabled": False, "reason": "origin_not_allowed"}
    state = limits.quota_state(shop)
    if state == "quota_exhausted":
        return {"enabled": False, "reason": state}
    return {"enabled": True, "reason": None}


def embed_settings(shop_id, origin):
    shop = store.get(shop_id)
    if shop is None:
        return None
    return {
        "shop": shop.id,
        "search": {"enabled": shop.search_enabled},
        "chat": chat_block(shop, origin),
    }
