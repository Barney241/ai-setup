from tidewell import fx, orders
from tidewell.errors import ShopError
from tidewell.money import round_money, show


def daily(store, date):
    todays = [o for o in orders.all_orders(store) if o["placed"] == date]
    if not todays:
        raise ShopError(f"No orders on {date}")
    by_currency = {}
    usd = 0
    for order in todays:
        currency = orders.currency_of(order)
        by_currency[currency] = round_money(by_currency.get(currency, 0) + order["total"], currency)
        usd += fx.to_usd(store, order["total"], currency)
    rows = [f"{date}: {len(todays)} orders"]
    rows += [f"  {currency} {show(amount, currency)}" for currency, amount in sorted(by_currency.items())]
    rows.append(f"  in USD {show(round_money(usd))}, average {show(round_money(usd / len(todays)))}")
    return "\n".join(rows)
