from dataclasses import dataclass


@dataclass(frozen=True)
class Partner:
    id: str
    name: str
    active: bool = True
    chat_allowed: bool = True


PARTNERS = {
    "direct": Partner("direct", "Direct"),
    "northbay": Partner("northbay", "Northbay Agency"),
    "quietco": Partner("quietco", "Quiet Commerce", chat_allowed=False),
    "lapsed": Partner("lapsed", "Lapsed Reseller", active=False),
}


def partner_for(shop):
    return PARTNERS.get(shop.partner_id)
