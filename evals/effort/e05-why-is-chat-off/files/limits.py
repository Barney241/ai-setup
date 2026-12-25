MONTHLY_CONVERSATIONS = {"starter": 200, "growth": 2000, "scale": 20000}


def quota_state(shop):
    allowance = MONTHLY_CONVERSATIONS.get(shop.plan, 0)
    if shop.conversations_this_month < allowance:
        return "ok"
    if shop.credit_balance > 0:
        return "using_credits"
    return "quota_exhausted"
