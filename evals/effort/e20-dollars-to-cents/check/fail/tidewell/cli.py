import argparse
import json
import sys

from tidewell import (
    cart, customers, fraud, giftcards, installments, invoices, ledger, loyalty, markdown, orders, payments, receipts,
    refunds, search, subscriptions, views,
)
from tidewell.errors import ShopError
from tidewell.money import parse, rate_in_cents, show
from tidewell.partners import affiliate, feed, marketplace, warehouse
from tidewell.reports import daily, export, payouts, summary, top
from tidewell.storage import Store


def build_parser():
    parser = argparse.ArgumentParser(prog="tidewell")
    parser.add_argument("--data", required=True)
    parser.add_argument("--today", default="2031-05-20")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, *names):
        sub = commands.add_parser(name)
        for each in names:
            sub.add_argument(each)
        return sub

    for name in ("quote", "place"):
        sub = command(name, "customer")
        sub.add_argument("items", nargs="+")
        sub.add_argument("--coupon")
        sub.add_argument("--round-up", action="store_true")
        if name == "place":
            sub.add_argument("--gift")
    for name in ("order", "receipt", "invoice", "charge", "risk", "handover"):
        command(name, "id")
    command("payment-event", "json")
    command("refund", "id", "amount", "reason")
    command("installments", "id", "count")
    command("gift-issue", "code", "amount", "currency")
    command("gift-show", "code")
    command("plan", "id")
    command("plan-change", "id", "plan")
    command("statement", "customer")
    command("loyalty", "customer")
    sub = command("search")
    sub.add_argument("--currency", default="USD")
    sub.add_argument("--min")
    sub.add_argument("--max")
    sub.add_argument("--sort", choices=("price", "rating"), default="price")
    command("facets", "currency")
    command("markdown", "sku", "percent", "currency")
    command("feed", "currency")
    command("marketplace", "json")
    command("affiliates", "month")
    command("daily", "date")
    command("top", "count")
    command("summary")
    command("export", "month")
    command("payout", "vendor")
    return parser


def as_json(value):
    return json.dumps(value, indent=1, ensure_ascii=False)


def run(store, args):
    name, today = args.command, args.today
    if name == "quote":
        return receipts.quote(cart.totals(store, args.customer, cart.parse_items(args.items), args.coupon, args.round_up))
    if name == "place":
        order = orders.place(store, today, args.customer, cart.parse_items(args.items), args.coupon, args.gift, args.round_up)
        return f"{order['id']} placed, {show(orders.due(order), order['currency'])} to pay"
    if name == "order":
        return as_json(views.order_view(store, args.id))
    if name == "receipt":
        return receipts.receipt(store, args.id)
    if name == "invoice":
        return invoices.invoice(store, args.id)
    if name == "charge":
        return as_json(payments.charge(store, args.id))
    if name == "payment-event":
        return payments.receive(store, today, json.loads(args.json))
    if name == "refund":
        currency = orders.currency_of(orders.get(store, args.id))
        return refunds.describe(*refunds.refund(store, today, args.id, parse(args.amount, currency), args.reason))
    if name == "installments":
        return installments.describe(store, args.id, int(args.count))
    if name == "gift-issue":
        card = giftcards.issue(store, today, args.code, parse(args.amount, args.currency), args.currency)
        return f"Gift card {card['code']} with {show(card['balance'], card['currency'])}"
    if name == "gift-show":
        card = giftcards.get(store, args.code)
        return f"Gift card {card['code']}: {show(card['balance'], card['currency'])} left, used {card['uses']} times"
    if name == "plan":
        return subscriptions.describe(subscriptions.get(store, args.id))
    if name == "plan-change":
        return subscriptions.change(store, today, args.id, args.plan)
    if name == "statement":
        return f"{customers.name(store, args.customer)}\n{ledger.statement(store, args.customer)}"
    if name == "loyalty":
        return loyalty.card(store, args.customer)
    if name == "risk":
        return fraud.risk(store, args.id)
    if name == "search":
        low, high = (None if text is None else rate_in_cents(float(text), args.currency) for text in (args.min, args.max))
        return search.search(store, args.currency, low, high, args.sort)
    if name == "facets":
        return search.facets(store, args.currency)
    if name == "markdown":
        return markdown.markdown(store, args.sku, float(args.percent), args.currency)
    if name == "feed":
        return as_json(feed.feed(store, args.currency))
    if name == "handover":
        return warehouse.handover(store, args.id)
    if name == "marketplace":
        return as_json(marketplace.take(store, today, json.loads(args.json)))
    if name == "affiliates":
        return as_json(affiliate.commissions(store, args.month))
    if name == "daily":
        return daily.daily(store, args.date)
    if name == "top":
        return top.top(store, int(args.count))
    if name == "summary":
        return summary.summary(store)
    if name == "export":
        return export.export(store, args.month)
    return payouts.payout(store, today, args.vendor)


def main(argv):
    args = build_parser().parse_args(argv)
    try:
        print(run(Store(args.data), args))
    except ShopError as problem:
        print(problem, file=sys.stdout)
        return 2
    return 0
