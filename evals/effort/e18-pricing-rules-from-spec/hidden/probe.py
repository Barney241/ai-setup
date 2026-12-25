import dataclasses
import importlib.util
import json
import random
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

sys.path.insert(0, sys.argv[1])
sys.dont_write_bytecode = True

from pricing import models
from pricing.engine import price_order
from pricing.models import Line, Order, Promotion

SHOP = timezone(timedelta(hours=2))
NOON = datetime(2031, 5, 14, 12, 0, tzinfo=SHOP)
GIFT, CLEAR = ("gift-card",), ("clearance",)
D = Decimal


def line(sku, quantity, price, category="misc", tags=(), breaks=()):
    return Line(sku, category, quantity, D(price), tuple((start, D(cost)) for start, cost in breaks), tags)


def promo(name, stage, kind, value=0, **extra):
    for key in ("minimum", "max_discount"):
        if key in extra:
            extra[key] = D(extra[key])
    return Promotion(name, stage, kind, D(value), **extra)


def quote(lines, promotions=(), currency="EUR", at=NOON, shipping="0", **extra):
    return price_order(Order(currency=currency, placed_at=at, lines=tuple(lines), shipping=D(shipping), **extra), list(promotions))


def gross(q):
    return [item.gross for item in q.lines]


def by_line(q):
    return [item.line_discount for item in q.lines]


def by_order(q):
    return [item.order_discount for item in q.lines]


def names(item):
    return list(item.promotions)


def refuses(*lines):
    try:
        quote(lines)
    except ValueError:
        return True
    return False


def currencies():
    five = [promo("a", "order", "amount", "1.5")]
    yield quote([line("A", 1, "1250")], currency="ISK").total, 1250
    yield quote([line("A", 1, "1.234")], currency="BHD").total, 1234
    yield quote([line("A", 2, "2.5")], five, currency="TND", shipping="0.75").total, 5000 - 1500 + 750
    yield quote([line("A", 3, "2.5")], currency="JPY").total, 8


def half_up():
    yield gross(quote([line("A", 1, "0.125"), line("B", 10, "0.0125"), line("C", 1, "0.145")])), [13, 13, 15]
    yield gross(quote([line("A", 3, "0.333"), line("B", 100, "0.0049")])), [100, 49]
    yield by_line(quote([line("A", 1, "2.50")], [promo("p", "line", "percent", 5)])), [13]
    yield by_line(quote([line("A", 3, "2.00")], [promo("p", "line", "amount", "0.015")])), [5]
    yield quote([line("A", 1, "2.50")], [promo("p", "order", "percent", 5)]).discount, 13
    yield quote([line("A", 1, "2.50")], shipping="0.125").shipping, 13


def price_breaks():
    steps = ((20, "0.50"), (5, "0.90"), (10, "0.70"))
    yield gross(quote([line("A", 4, "1.00", breaks=steps)])), [400]
    yield gross(quote([line("A", 5, "1.00", breaks=steps)])), [450]
    yield gross(quote([line("A", 19, "1.00", breaks=steps)])), [1330]
    yield gross(quote([line("A", 6, "1.00", breaks=steps), line("B", 9, "1.00"), line("A", 4, "1.10", breaks=((8, "1.05"),)), line("A", 1, "2.00")])), [420, 900, 420, 200]


def empty_and_zero():
    half = [promo("p", "line", "percent", 50), promo("q", "order", "amount", 1), promo("s", "shipping", "free")]
    q = quote([], half, shipping="4.00")
    yield [len(q.lines), q.subtotal, q.discount, q.shipping, q.shipping_discount, q.rounding, q.total, names(q)], [0, 0, 0, 0, 0, 0, 0, []]
    q = quote([line("A", 0, "3.00"), line("B", 1, "10.00")], half, shipping="4.00")
    yield [[i.sku, i.gross, i.line_discount, i.order_discount, i.net, names(i)] for i in q.lines], [["A", 0, 0, 0, 0, []], ["B", 1000, 500, 100, 400, ["p"]]]
    q = quote([line("A", 0, "3.00")], half, shipping="4.00")
    yield [q.shipping, q.total, names(q)], [0, 0, []]
    yield refuses(line("A", -1, "3.00")), True
    yield refuses(line("A", 1, "3.00"), line("B", 2, "-0.01")), True


def running(at, **extra):
    codes = ("K",) if "code" in extra else ()
    return quote([line("A", 1, "10.00")], [promo("p", "line", "percent", 10, **extra)], at=at, codes=codes).discount == 100


def dates():
    day = date(2031, 5, 14)
    utc = timezone.utc
    west = timezone(timedelta(hours=-7))
    yield running(datetime(2031, 5, 13, 21, 59, tzinfo=utc), starts_on=day), False
    yield running(datetime(2031, 5, 13, 22, 0, tzinfo=utc), starts_on=day), True
    yield running(datetime(2031, 5, 14, 21, 59, 59, tzinfo=utc), ends_on=day), True
    yield running(datetime(2031, 5, 14, 22, 0, tzinfo=utc), ends_on=day), False
    yield running(datetime(2031, 5, 14, 16, 0, tzinfo=west), ends_on=day), False
    yield running(datetime(2031, 5, 14, 23, 30), starts_on=day, ends_on=day), True
    yield running(datetime(2031, 5, 15, 0, 0), ends_on=day), False


def code_grace():
    day = date(2031, 5, 14)
    yield running(datetime(2031, 5, 15, 2, 59, 59, tzinfo=SHOP), ends_on=day, code="K"), True
    yield running(datetime(2031, 5, 15, 0, 59, tzinfo=timezone.utc), ends_on=day, code="K"), True
    yield running(datetime(2031, 5, 15, 3, 0, tzinfo=SHOP), ends_on=day, code="K"), False
    yield running(datetime(2031, 5, 15, 1, 0, tzinfo=SHOP), ends_on=day), False
    yield running(datetime(2031, 5, 13, 23, 0, tzinfo=SHOP), starts_on=day, code="K"), False


def who_can_use():
    basket = [line("A", 1, "10.00")]
    coded = [promo("p", "line", "percent", 10, code=" Spring ")]
    yield quote(basket, coded).discount, 0
    yield quote(basket, coded, codes=("  sPRING",)).discount, 100
    yield quote(basket, coded, codes=("spring", "SPRING ")).discount, 100
    trade = [promo("p", "line", "percent", 10, tiers=("trade", "school"))]
    yield [quote(basket, trade, tier=tier).discount for tier in ("retail", "trade", "school")], [0, 100, 100]
    dollars = [promo("p", "order", "amount", 1, currency="USD")]
    yield [quote(basket, dollars, currency=currency).discount for currency in ("EUR", "USD")], [0, 100]


def scope():
    basket = [line("A", 1, "10.00", "paper"), line("B", 1, "10.00", "paper/cards/thick"), line("C", 1, "10.00", "paperclips"), line("D", 1, "10.00", "pens")]
    for stage, read in (("line", by_line), ("order", by_order)):
        yield read(quote(basket, [promo("p", stage, "percent", 10, categories=("paper",))])), [100, 100, 0, 0]
        yield read(quote(basket, [promo("p", stage, "percent", 10, categories=("paper/cards",), skus=("D",))])), [0, 100, 0, 100]
        yield read(quote(basket, [promo("p", stage, "percent", 10, skus=("A", "D"), exclude_skus=("A",))])), [0, 0, 0, 100]
        yield read(quote(basket, [promo("p", stage, "percent", 10, exclude_skus=("B",))])), [100, 0, 100, 100]


def tagged_lines():
    basket = [line("A", 1, "10.00"), line("G", 1, "10.00", tags=GIFT), line("C", 1, "10.00", tags=CLEAR)]
    q = quote(basket, [promo("p", "line", "percent", 10, skus=("A", "G", "C"))])
    yield [by_line(q), q.subtotal, q.total], [[100, 0, 0], 3000, 2900]
    yield by_order(quote(basket, [promo("p", "order", "percent", 10)])), [100, 0, 100]
    yield by_order(quote(basket, [promo("p", "order", "amount", 3, minimum="20.01")])), [0, 0, 0]
    yield by_order(quote(basket, [promo("p", "order", "amount", 3, minimum="20")])), [150, 0, 150]


def break_lines():
    basket = [line("A", 10, "1.00", breaks=((10, "0.80"),)), line("B", 1, "8.00", breaks=((10, "0.80"),))]
    yield by_line(quote(basket, [promo("p", "line", "percent", 10)])), [0, 80]
    yield by_line(quote(basket, [promo("p", "line", "percent", 10, allow_breaks=True)])), [80, 80]
    yield by_line(quote(basket, [promo("p", "line", "percent", 10, minimum="8.01")])), [0, 0]
    yield by_order(quote(basket, [promo("p", "order", "percent", 10)])), [80, 80]
    yield by_line(quote(basket, [promo("p", "line", "multibuy", group_size=11, free_units=1, allow_breaks=True)])), [80, 0]


def trade_breaks():
    basket = [line("A", 3, "1.00", breaks=((5, "0.80"), (8, "0.60")))]
    yield [gross(quote(basket, tier=tier)) for tier in ("retail", "trade")], [[300], [240]]
    yield gross(quote([line("A", 2, "1.00", breaks=((5, "0.80"),))], tier="trade")), [200]
    split = [line("A", 2, "1.00", breaks=((7, "0.50"),)), line("A", 2, "1.00", breaks=((9, "0.50"),))]
    yield gross(quote(split, tier="trade")), [100, 200]
    yield by_line(quote(basket, [promo("p", "line", "percent", 10)], tier="trade")), [0]


def minimums():
    basket = [line("A", 2, "10.00", "paper"), line("B", 1, "50.00", "pens"), line("C", 1, "5.00", "paper", CLEAR)]
    yield [quote(basket, [promo("p", "line", "percent", 10, categories=("paper",), minimum=least)]).discount for least in ("20", "20.01")], [200, 0]
    earlier = promo("a", "line", "percent", 10, priority=9)
    yield quote([line("A", 1, "20.00")], [earlier, promo("p", "line", "amount", 1, minimum="20")]).discount, 300
    single = [line("A", 1, "20.00")]
    yield [quote(single, [earlier, promo("p", "order", "amount", 3, minimum=least)]).discount for least in ("18", "18.01")], [500, 200]
    yield quote(single, [earlier, promo("p", "order", "amount", 5, priority=2), promo("q", "order", "percent", 10, minimum="18")]).discount, 200 + 500 + 130
    withgift = single + [line("G", 1, "50.00", tags=GIFT)]
    off = promo("o", "order", "amount", 5)
    yield [quote(withgift, [off, promo("s", "shipping", "free", minimum=least)], shipping="4").shipping_discount for least in ("15", "15.01")], [400, 0]


def multibuy():
    basket = [line("A", 4, "3.00"), line("C", 4, "2.00"), line("B", 1, "1.00")]
    yield by_line(quote(basket, [promo("p", "line", "multibuy", group_size=3, free_units=1)])), [0, 400, 60]
    same = [line("A", 5, "1.00"), line("B", 5, "1.00")]
    yield by_line(quote(same, [promo("p", "line", "multibuy", group_size=5, free_units=1)])), [200, 0]
    yield by_line(quote(same[:1], [promo("p", "line", "multibuy", group_size=6, free_units=2)])), [0]
    yield by_line(quote([line("A", 5, "0.125")], [promo("p", "line", "multibuy", group_size=5, free_units=1)])), [13]
    tagged = [line("A", 2, "3.00"), line("C", 4, "0.50", tags=CLEAR), line("B", 3, "2.00")]
    yield by_line(quote(tagged, [promo("p", "line", "multibuy", group_size=5, free_units=1)])), [0, 0, 200]


def multibuy_with_others():
    basket = [line("X", 2, "3.00", "pens"), line("Y", 2, "2.00")]
    bundle = promo("m", "line", "multibuy", group_size=4, free_units=1)
    yield by_line(quote(basket, [bundle, promo("p", "line", "percent", 40, priority=5, categories=("pens",))])), [240, 200]
    basket = [line("X", 3, "1.00"), line("Z", 3, "5.00")]
    bundle = promo("m", "line", "multibuy", group_size=6, free_units=1)
    q = quote(basket, [bundle, promo("e", "line", "percent", 50, exclusive=True, skus=("X",))])
    yield [by_line(q), names(q)], [[150, 0], ["e"]]
    q = quote(basket, [bundle, promo("t", "line", "percent", 10, priority=-1)])
    yield by_line(q), [120, 150]


def line_stacking():
    basket = [line("A", 1, "100.00")]
    yield quote(basket, [promo("p", "line", "percent", 10, priority=1), promo("a", "line", "amount", 20, priority=5)]).discount, 2800
    yield quote(basket, [promo("a", "line", "amount", 20, priority=1), promo("p", "line", "percent", 10, priority=5)]).discount, 3000
    yield quote(basket, [promo("b9", "line", "amount", 20), promo("b10", "line", "percent", 10)]).discount, 3000
    yield quote([line("A", 4, "5.00")], [promo("a", "line", "amount", 1, max_discount="1.00")]).discount, 400


def line_limit():
    basket = [line("A", 1, "100.00")]
    q = quote(basket, [promo("a", "line", "percent", 50), promo("b", "line", "amount", 30), promo("c", "line", "percent", 10)])
    yield [by_line(q), names(q.lines[0]), names(q)], [[6000], ["a", "b"], ["a", "b"]]
    yield by_line(quote([line("A", 1, "0.99"), line("B", 1, "10.00")], [promo("a", "line", "percent", 80)])), [59, 600]
    yield by_line(quote([line("A", 2, "1.00")], [promo("a", "line", "amount", 5)])), [120]


def exclusive_lines():
    basket = [line("A", 1, "100.00")]
    pair = [promo("a", "line", "percent", 10), promo("b", "line", "percent", 10)]
    yield names(quote(basket, pair + [promo("e", "line", "percent", 19, exclusive=True, priority=9)])), ["a", "b"]
    q = quote(basket, pair + [promo("e", "line", "percent", 20, exclusive=True)])
    yield [q.discount, names(q)], [2000, ["e"]]
    q = quote(basket, [promo("a", "line", "percent", 25, exclusive=True), promo("z", "line", "amount", 25, exclusive=True, priority=1)])
    yield [q.discount, names(q)], [2500, ["z"]]
    yield names(quote(basket, [promo("n", "line", "percent", 60), promo("e", "line", "percent", 90, exclusive=True, priority=3)])), ["n"]
    q = quote([line("A", 1, "10.00"), line("B", 1, "50.00")], [promo("n", "line", "percent", 10), promo("e", "line", "amount", 3, exclusive=True)])
    yield [by_line(q), [names(i) for i in q.lines], names(q)], [[300, 500], [["e"], ["n"]], ["e", "n"]]


def order_amounts():
    yield quote([line(sku, 1, "1.05") for sku in "ABC"], [promo("p", "order", "percent", 10)]).discount, 32
    big = [line("A", 1, "100.00", "paper"), line("B", 1, "5.00", "pens")]
    yield quote(big[:1], [promo("a", "order", "percent", 10), promo("b", "order", "percent", 10)]).discount, 1900
    yield quote(big[:1], [promo("a", "order", "percent", 50, max_discount="12.50")]).discount, 1250
    yield by_order(quote(big, [promo("a", "order", "amount", 20, categories=("pens",))])), [0, 500]
    q = quote(big, [promo("a", "order", "amount", 21, priority=2), promo("b", "order", "percent", 10, categories=("paper",))])
    yield by_order(q), [2000 + 800, 100]


def order_exclusive():
    basket = [line("A", 1, "100.00")]
    small = promo("e", "order", "percent", 5, exclusive=True)
    large = promo("n", "order", "percent", 30, priority=9)
    q = quote(basket, [small, large, promo("l", "line", "percent", 10), promo("s", "shipping", "free")], shipping="3")
    yield [q.discount, q.shipping_discount, names(q)], [1450, 300, ["l", "e", "s"]]
    unmet = promo("e", "order", "percent", 5, exclusive=True, minimum="100.01")
    yield quote(basket, [unmet, large]).discount, 3000
    nothing = promo("e", "order", "percent", 5, exclusive=True, categories=("pens",))
    yield quote(basket, [nothing, large]).discount, 3000
    yield names(quote(basket, [promo("f", "order", "percent", 40, exclusive=True), promo("g", "order", "percent", 5, exclusive=True, priority=1)])), ["g"]


def overall_limit():
    half = promo("l", "line", "percent", 50)
    most = promo("o", "order", "percent", 60)
    yield quote([line("A", 1, "100.00")], [half, most], shipping="50").discount, 7500
    q = quote([line("A", 1, "100.00"), line("G", 1, "100.00", tags=GIFT)], [half, most])
    yield [by_line(q), by_order(q)], [[5000, 0], [2500, 0]]
    yield quote([line("A", 1, "100.00"), line("C", 1, "40.00", tags=CLEAR)], [promo("o", "order", "percent", 90)]).discount, 10500
    q = quote([line("A", 1, "1.01")], [promo("o", "order", "percent", 70), promo("q", "order", "amount", 1), promo("r", "order", "amount", 1)])
    yield [q.discount, names(q)], [75, ["o", "q"]]


def spreading():
    yield by_order(quote([line(sku, 1, "1.00") for sku in "ABC"], [promo("o", "order", "amount", 1)])), [34, 33, 33]
    yield by_order(quote([line("A", 1, "1.50"), line("B", 1, "2.50"), line("C", 1, "6.00")], [promo("o", "order", "amount", "0.07")])), [1, 2, 4]
    pair = [line("A", 1, "10.00"), line("B", 1, "10.00")]
    yield by_order(quote(pair, [promo("l", "line", "percent", 50, skus=("A",)), promo("o", "order", "amount", 3)])), [100, 200]
    yield by_order(quote(pair, [promo("a", "order", "amount", 5, skus=("A",)), promo("b", "order", "amount", 3)])), [600, 200]


def shipping():
    basket = [line("A", 1, "10.00")]
    free = promo("s", "shipping", "free")
    capped = promo("c", "shipping", "free", priority=9, max_discount="3")
    q = quote(basket, [capped, free], shipping="5.90")
    yield [q.shipping, q.shipping_discount, q.discount, q.total, names(q)], [590, 590, 0, 1000, ["s"]]
    q = quote(basket, [capped], shipping="5.90")
    yield [q.shipping_discount, q.total], [300, 1290]
    yield names(quote(basket, [free, promo("t", "shipping", "free", priority=1, max_discount="8")], shipping="5.90")), ["t"]
    odd = promo("x", "shipping", "free", exclusive=True, categories=("pens",))
    yield names(quote(basket, [odd, promo("o", "order", "amount", 1)], shipping="5.90")), ["o", "x"]
    q = quote([line("G", 2, "10.00", tags=GIFT), line("A", 0, "10.00")], [free], shipping="5.90")
    yield [q.shipping, q.shipping_discount, q.total, names(q)], [0, 0, 2000, []]


def swiss_rounding():
    for price, charge, change, total in (("10.02", "0", -2, 1000), ("10.03", "0", 2, 1005), ("10.01", "0.02", 2, 1005), ("10.05", "0", 0, 1005)):
        q = quote([line("A", 1, price)], currency="CHF", shipping=charge)
        yield [q.rounding, q.total], [change, total]
    q = quote([line("A", 1, "10.02")])
    yield [q.rounding, q.total], [0, 1002]


def promotion_lists():
    basket = [line("A", 1, "100.00", "paper"), line("B", 1, "100.00", "pens")]
    offers = [
        promo("s", "shipping", "free", priority=99),
        promo("o2", "order", "amount", 1, priority=5),
        promo("o1", "order", "amount", 1, priority=50),
        promo("z", "line", "percent", 5, priority=1),
        promo("k", "line", "percent", 5, categories=("pens",), priority=2),
        promo("zero", "line", "percent", 0, priority=3),
    ]
    q = quote(basket, offers, shipping="1")
    yield [names(q), [names(i) for i in q.lines]], [["k", "z", "o1", "o2", "s"], [["z"], ["k", "z"]]]


STATUS_OFFERS = [
    promo("a", "line", "percent", 10, code="old", ends_on=date(2031, 5, 1), tiers=("trade",)),
    promo("b", "line", "percent", 10, code="VIP", tiers=("trade",), minimum="900"),
    promo("c", "order", "amount", 1, code="usd", currency="USD"),
    promo("d", "order", "amount", 1, code="big", minimum="900"),
    promo("e", "line", "percent", 10, code="pens", categories=("pens",)),
    promo("f", "order", "percent", 5, code="solo", exclusive=True),
    promo("g", "order", "percent", 30, code="lost", priority=4),
    promo("h", "shipping", "free", code="post", minimum="95"),
    promo("i", "shipping", "free", code="ship"),
    promo("j", "line", "amount", 1, code="soon", starts_on=date(2031, 6, 1)),
]


def code_statuses():
    entered = ("old", "Vip", "USD", "big", "pens", " solo ", "SOLO", "lost", "post", "ship", "soon", "nope", "  ", "")
    q = quote([line("A", 1, "100.00")], STATUS_OFFERS, codes=entered, shipping="2")
    yield dict(q.codes), {
        "OLD": "inactive", "VIP": "not_eligible", "USD": "not_eligible", "BIG": "below_minimum", "PENS": "no_effect", "SOLO": "applied",
        "LOST": "no_effect", "POST": "applied", "SHIP": "no_effect", "SOON": "inactive", "NOPE": "unknown",
    }
    yield dict(quote([], STATUS_OFFERS, codes=("ship", "big", "nope")).codes), {"SHIP": "no_effect", "BIG": "below_minimum", "NOPE": "unknown"}
    yield dict(quote([line("A", 1, "100.00")], STATUS_OFFERS).codes), {}


def shared_codes():
    late = promo("a", "line", "percent", 10, code="MAY", ends_on=date(2031, 5, 1))
    trade = promo("b", "line", "percent", 10, code="may", tiers=("trade",))
    big = promo("c", "order", "amount", 1, code="May", minimum="900")
    works = promo("d", "order", "amount", 2, code="may")
    basket = [line("A", 1, "100.00")]
    for offers, status in (([late, trade], "not_eligible"), ([big, late, trade], "below_minimum"), ([works, big, late], "applied"), ([late], "inactive")):
        for listed in (offers, offers[::-1]):
            yield dict(quote(basket, listed, codes=("may",)).codes), {"MAY": status}


def example():
    basket = [
        line("CARD-A", 3, "2.35", "paper/cards"),
        line("PEN-B", 5, "1.99", "pens"),
        line("BOX-C", 1, "14.90", "storage", CLEAR),
        line("GIFT", 1, "20.00", "gifts", GIFT),
    ]
    offers = [
        promo("cards", "line", "percent", 15, categories=("paper",), priority=5),
        promo("three-two", "line", "multibuy", group_size=3, free_units=1, exclusive=True),
        promo("desk", "order", "percent", 5, code="DESK5", minimum="25"),
        promo("post", "shipping", "free", minimum="25", max_discount="4"),
    ]
    q = quote(basket, offers, shipping="5.90", codes=("desk5",))
    yield [[i.gross, i.line_discount, i.order_discount, i.net, names(i)] for i in q.lines], [
        [705, 106, 30, 569, ["cards"]], [995, 398, 30, 567, ["three-two"]], [1490, 0, 74, 1416, []], [2000, 0, 0, 2000, []],
    ]
    yield [q.subtotal, q.discount, q.shipping, q.shipping_discount, q.rounding, q.total], [5190, 638, 590, 400, 0, 4742]
    yield [names(q), dict(q.codes)], [["cards", "three-two", "desk", "post"], {"DESK5": "applied"}]


def books_balance():
    pick = random.Random(18)
    for _ in range(150):
        basket = [
            line(f"S{pick.randrange(5)}", pick.randrange(7), f"{pick.randrange(1, 3000) / 100:.2f}", pick.choice(("paper", "paper/cards", "pens")), pick.choice(((), (), GIFT, CLEAR)))
            for _ in range(pick.randrange(1, 6))
        ]
        offers = [
            promo("a", "line", "percent", pick.randrange(1, 80), priority=pick.randrange(3)),
            promo("b", "line", "amount", f"{pick.randrange(1, 400) / 100:.2f}", priority=pick.randrange(3), categories=("paper",)),
            promo("c", "line", "multibuy", group_size=3, free_units=1, exclusive=pick.random() < 0.5),
            promo("d", "order", "percent", pick.randrange(1, 70), priority=pick.randrange(3)),
            promo("e", "order", "amount", pick.randrange(1, 30), priority=pick.randrange(3), categories=("pens",)),
            promo("f", "shipping", "free", max_discount=pick.randrange(1, 9)),
        ]
        q = quote(basket, offers, currency="CHF", shipping="4.37")
        mixed = offers[:]
        pick.shuffle(mixed)
        yield quote(basket, mixed, currency="CHF", shipping="4.37") == q, True
        yield all(i.net == i.gross - i.line_discount - i.order_discount and i.net >= 0 and i.order_discount >= 0 for i in q.lines), True
        yield q.subtotal, sum(gross(q))
        yield q.discount, sum(by_line(q)) + sum(by_order(q))
        yield q.total, q.subtotal - q.discount + q.shipping - q.shipping_discount + q.rounding
        yield all(i.line_discount <= i.gross * 60 // 100 for i in q.lines), True
        yield q.discount <= sum(i.gross for i, item in zip(q.lines, basket) if item.tags != GIFT) * 75 // 100, True


def shape(module):
    kinds = (module.Line, module.Order, module.Promotion, module.LineQuote, module.Quote)
    return [[(f.name, f.default is dataclasses.MISSING, None if f.default is dataclasses.MISSING else f.default) for f in dataclasses.fields(kind)] for kind in kinds]


def same_models():
    spec = importlib.util.spec_from_file_location("original_models", sys.argv[2])
    original = importlib.util.module_from_spec(spec)
    sys.modules["original_models"] = original
    spec.loader.exec_module(original)
    yield shape(models), shape(original)


ROWS = (
    currencies, half_up, price_breaks, empty_and_zero, dates, code_grace, who_can_use, scope, tagged_lines, break_lines, trade_breaks, minimums,
    multibuy, multibuy_with_others, line_stacking, line_limit, exclusive_lines, order_amounts, order_exclusive, overall_limit, spreading, shipping,
    swiss_rounding, promotion_lists, code_statuses, shared_codes, example, books_balance, same_models,
)
results = {}
for row in ROWS:
    try:
        wrong = [f"case {number}: got {got!r}, expected {expected!r}" for number, (got, expected) in enumerate(row(), 1) if got != expected]
        results[row.__name__] = not wrong
        for text in wrong[:3]:
            print(row.__name__, text)
    except BaseException as error:
        results[row.__name__] = False
        print(row.__name__, repr(error))
print("\nPROBE " + json.dumps(results))
